"""Recognize explicit local read requests without using conversation history."""

import re
from dataclasses import dataclass
from uuid import UUID

from app.schemas.plan import (
    Plan,
    PlanCatalog,
    PlanIntent,
    PlanReferenceError,
    PlanStep,
    PlanTool,
    WorkerHint,
    parse_plan,
)

_THAI = re.compile(r"[\u0e00-\u0e7f]")
_ACTION = re.compile(
    r"^(?:(?:please|could you|can you)\s+)?(?:show|check|collect|read|display|list)\b"
    r"|^(?:ช่วย\s*|ขอ\s*|ให้\s*)?(?:ดู|ตรวจ|แสดง|อ่าน|ลิสต์|รายชื่อ|รายการไฟล์)"
)
_PREFIX = re.compile(
    r"^use\s+(?:a local tool|codex|claude)\s+to\s+"
    r"|^(?:ใช้|ให้)\s*(?:codex|claude)\s*(?:ช่วย\s*)?"
)
_CLOUD_PREFIX = re.compile(
    r"^use\s+(?:codex|claude)\s+to\b|^(?:ใช้|ให้)\s*(?:codex|claude)\b"
)
_FOLLOWUP = re.compile(r"^(?:หมายถึง|ที่ถามคือ|คืออยาก|i mean\b)\s*[:：,]?\s*")
_HARDWARE = r"cpu|ram|gpu|vram|ซีพียู|จีพียู|แรม|หน่วยความจำ"
_METRICS = re.compile(
    r"\b(?:system status|(?:this |my )?(?:computer|machine)(?:'s)? status|"
    r"(?:computer|machine)'s resources|system memory)\b"
    rf"|(?<![a-z0-9_])(?:{_HARDWARE})(?![a-z0-9_])"
    r"|สถานะ(?:ระบบ|เครื่อง)|ทรัพยากร"
)
_SHORT_METRICS = re.compile(
    rf"(?:(?:การใช้งาน|อัตราการใช้งาน|โหลด|สถานะ)\s*(?:ของ\s*)?(?:{_HARDWARE})"
    rf"|(?:{_HARDWARE})\s*(?:usage|utilization|load|ใช้อยู่เท่าไร|ใช้เท่าไหร่))"
    r"\s*(?:ของเครื่อง(?:นี้|ตัวเอง|ผม|ฉัน)?)?\s*(?:ตอนนี้)?\s*(?:หน่อย)?\s*(?:ครับ|ค่ะ|คะ)?[?!.]*"
)
_CAPABILITIES = re.compile(
    r"(?:สามารถ|ช่วย)?\s*ทำอะไรกับเครื่อง(?:นี้|ตัวเอง)?ได้บ้าง(?:ตอนนี้)?"
    r"\s*(?:ครับ|ค่ะ|คะ)?[?!.]*"
    r"|what can you (?:do with|see on|check on) (?:this|my) (?:computer|machine)[?!.]*"
)
_LIVE_QUESTION = re.compile(
    r"^how much\b.*\b(?:using|in use|available|right now)\b"
    r"|^(?:ตอนนี้)?(?:เครื่อง|ระบบ|หน่วยความจำ|แรม|ซีพียู).*?(?:เท่าไร|เท่าไหร่)"
)
_FILES = re.compile(r"\b(?:files|project.*entries)\b|ไฟล์|รายการในโปรเจกต์")
_SEQUENCE = re.compile(r"\s*(?:,?\s+(?:and\s+)?then\s+|แล้ว(?:ค่อย|จึง)?)\s*")
_NEGATION = re.compile(r"\b(?:don['’]t|do not|never)\b|ห้าม|ไม่ต้อง|อย่า|ไม่ได้ขอให้")
_UNSUPPORTED = re.compile(
    r"\b(?:close|kill|delete|install|restart|shutdown|reboot|upload|execute)\b"
    r"|ปิดโปรแกรม|ลบไฟล์|ติดตั้ง|รีสตาร์ต|อัปโหลด"
)
_LOCAL = re.compile(r"\blocal tool\b|เครื่องมือ[^\s]*ในเครื่อง")
_UNSELECTED = re.compile(
    r"\bunregistered\b|haven't decided|not sure which|ไม่ได้ลงทะเบียน|ไม่แน่ใจ"
)
_UUID = re.compile(r"\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b")
_VAGUE = re.compile(
    r"(?:please )?(?:do (?:it|that) for me|help me(?: with (?:it|this))?)"
    r"|(?:ช่วย)?(?:ทำให้หน่อย|จัดการให้หน่อย|ช่วยหน่อย)(?:ครับ|ค่ะ)?"
)
_DOWNLOADS_NAME = re.compile(r"\bdownloads\b|ดาวน์โหลด")
_DESKTOP_COMMANDS = re.compile(r"\b(?:buttons?|menus?|controls?)\b|ปุ่ม|เมนู")
_DOWNLOADS_QUESTION = re.compile(
    r"^what (?:buttons|menus|controls)\b|^หน้าต่าง.*(?:มีปุ่ม|มีเมนู)"
)
_NATURAL_REQUEST = re.compile(
    r"^(?:(?:could|can|may) i (?:see|get|have)|i(?:'d| would) like to (?:see|know)|"
    r"(?:could|can|would) you (?:tell|give|show) me|what(?:'s| is) .+? right now)\b"
    r"|^(?:(?:ผม|ฉัน)\s*)?(?:อยาก(?:รู้|ดู|ทราบ)|รบกวน(?:ขอ|ดู|เช็ก|เช็ค|บอก)|ขอทราบ)"
)
_METRIC_FOLLOWUP = re.compile(
    rf"(?:and |what about )(?:the )?(?:{_HARDWARE})(?: now)?[?.!]*"
    rf"|(?:แล้ว|ส่วน)\s*(?:{_HARDWARE})\s*(?:ล่ะ|ละครับ|ล่ะคะ|หละ)[?.!]*"
)
_OUTSIDE_READ = re.compile(
    r"\b(?:open|send|share|upload|download|delete|edit|move|install|run|execute|shell|"
    r"terminal|codex|claude|cloud|password|token|credentials?)\b"
    r"|เปิด|ส่งออก|ลบ|แก้ไข|ย้าย|พาสเวิร์ด|รหัสผ่าน|คีย์ลับ|เทอร์มินัล"
)
_LIVE_METRICS = re.compile(
    r"\b(?:current|now|available|free|usage|utilization|load|in use|status)\b"
    r"|ตอนนี้|ปัจจุบัน|เหลือ|ใช้อยู่|การใช้งาน|สถานะ"
)
_CONCEPT = re.compile(
    r"\b(?:definition|meaning|means?|stands for|what is an?|how to|difference between)\b"
    r"|คืออะไร|หมายความว่า|ความหมาย|วิธี|ความต่าง|ความแตกต่าง"
)
_PROJECT = re.compile(r"\bproject\b|โครงการ|โปรเจกต์")
_SELECTED_PROJECT = re.compile(r"\bselected project\b|(?:โครงการ|โปรเจกต์)ที่เลือก")
_COMPOUND_EFFECT = re.compile(
    r"\b(?:and|then) (?:open|send|share|move|edit|run)\b|แล้ว\s*(?:เปิด|ส่ง|ย้าย|แก้ไข|รัน)"
)
_READ_INTENTS = {
    PlanTool.SYSTEM_STATUS: PlanIntent.SYSTEM_STATUS,
    PlanTool.LIST_PROJECT_FILES: PlanIntent.LIST_PROJECT_FILES,
    PlanTool.DOWNLOADS_CONTROLS: PlanIntent.DOWNLOADS_CONTROLS,
}


@dataclass(frozen=True)
class ReadScope:
    tool: PlanTool
    project_id: str | None = None

    @property
    def intent(self) -> PlanIntent:
        return _READ_INTENTS[self.tool]

    def proposal(self) -> Plan:
        return Plan(
            intent=self.intent, requires_clarification=False,
            steps=(PlanStep(
                id="read", worker_hint=WorkerHint.LOCAL, tool=self.tool,
                project_id=self.project_id, instruction="Read the requested information.",
            ),),
        )

    def validate(self, plan: Plan) -> None:
        if plan.intent == PlanIntent.CLARIFICATION and plan.requires_clarification:
            return
        if plan.intent == PlanIntent.CHAT and not plan.steps:
            return
        if (
            plan.intent != self.intent or len(plan.steps) != 1
            or plan.steps[0].tool != self.tool
            or plan.steps[0].project_id != self.project_id
            or plan.steps[0].worker_hint not in {WorkerHint.AUTO, WorkerHint.LOCAL}
            or plan.steps[0].depends_on
        ):
            raise PlanReferenceError("The proposal exceeds the scoped local read.")


def natural_read_scope(
    message: str, catalog: PlanCatalog, selected_project: UUID | None,
    previous_user: str | None,
) -> ReadScope | Plan | None:
    text = " ".join(message.casefold().split())
    if len(text) > 320 or _NEGATION.search(text) or _CONCEPT.search(text):
        return None
    if _METRIC_FOLLOWUP.fullmatch(text):
        if previous_user is None:
            return clarification(message)
        prior = explicit_read_plan(previous_user, catalog, selected_project)
        prior_scope = natural_read_scope(previous_user, catalog, selected_project, None)
        if not (
            (prior is not None and len(prior.steps) == 1
             and prior.steps[0].tool == PlanTool.SYSTEM_STATUS)
            or (isinstance(prior_scope, ReadScope) and prior_scope.tool == PlanTool.SYSTEM_STATUS)
        ):
            return clarification(message)
        return ReadScope(PlanTool.SYSTEM_STATUS) if PlanTool.SYSTEM_STATUS in catalog.tools else clarification(message)
    if not _NATURAL_REQUEST.search(text):
        return None
    if _OUTSIDE_READ.search(text) or _SEQUENCE.search(text) or _UNSUPPORTED.search(text):
        return clarification(message)
    tools = [
        tool for tool, present in (
            (PlanTool.SYSTEM_STATUS, _METRICS.search(text) and _LIVE_METRICS.search(text)),
            (PlanTool.LIST_PROJECT_FILES, _FILES.search(text) and (_PROJECT.search(text) or _UUID.search(text))),
            (PlanTool.DOWNLOADS_CONTROLS, _DOWNLOADS_NAME.search(text) and _DESKTOP_COMMANDS.search(text)),
        ) if present
    ]
    if not tools:
        return None
    if len(tools) != 1 or tools[0] not in catalog.tools:
        return clarification(message)
    if tools[0] != PlanTool.LIST_PROJECT_FILES:
        return ReadScope(tools[0])
    mentions = set(_UUID.findall(text))
    if selected_project is not None:
        mentions.add(str(selected_project))
    if len(mentions) != 1 or _UNSELECTED.search(text):
        return clarification(message, project=True)
    project = next(iter(mentions))
    if project not in catalog.project_ids:
        return clarification(message, project=True)
    scope = ReadScope(PlanTool.LIST_PROJECT_FILES, project)
    if selected_project is not None and _SELECTED_PROJECT.search(text):
        if WorkerHint.LOCAL not in catalog.workers:
            return clarification(message)
        return parse_plan(scope.proposal().model_dump_json(), catalog)
    return scope


def is_unspecified_request(message: str) -> bool:
    text = " ".join(message.casefold().split()).rstrip(".?!")
    return bool(_VAGUE.fullmatch(text))


def clarification(text: str, *, project: bool = False) -> Plan:
    if project:
        question = (
            "ต้องการดูรายการไฟล์ของโครงการที่ลงทะเบียนไว้โครงการไหนครับ?"
            if _THAI.search(text)
            else "Which registered project should I list files for?"
        )
    else:
        question = (
            "ต้องการให้ดูสถานะเครื่อง ดูรายการไฟล์ของโครงการ หรือช่วยตอบคำถามอะไรครับ?"
            if _THAI.search(text)
            else "Would you like system status, a project file list, or help with a question?"
        )
    return Plan(
        intent=PlanIntent.CLARIFICATION, requires_clarification=True, question=question
    )


def explicitly_requests_cloud(message: str) -> bool:
    return bool(_CLOUD_PREFIX.match(_FOLLOWUP.sub("", message.strip().casefold())))


def capability_reply(message: str, catalog: PlanCatalog) -> Plan | None:
    if not _CAPABILITIES.fullmatch(" ".join(message.casefold().split())):
        return None
    thai = bool(_THAI.search(message))
    descriptions = []
    if PlanTool.SYSTEM_STATUS in catalog.tools:
        descriptions.append(
            "ดูการใช้งาน CPU, RAM และข้อมูล GPU ที่เครื่องรายงาน"
            if thai
            else "read current CPU, RAM, and available GPU metrics"
        )
    if PlanTool.LIST_PROJECT_FILES in catalog.tools:
        descriptions.append(
            "ดูรายชื่อไฟล์ระดับแรกของโครงการที่ลงทะเบียนและระบุไว้"
            if thai
            else "list top-level files in a specified registered project"
        )
    if thai:
        reply = "จากแชตนี้ผมช่วยตอบคำถามได้ครับ"
        if descriptions:
            reply += " งานบนเครื่องที่เรียกได้คือ " + " และ ".join(descriptions) + " ครับ"
    else:
        reply = "I can answer questions in this chat."
        if descriptions:
            reply += " I can also " + " and ".join(descriptions) + "."
    return Plan(intent=PlanIntent.CHAT, requires_clarification=False, reply=reply)


def _read_tool(clause: str) -> PlanTool | None:
    # The request may start by naming a worker, but that does not authorize it.
    body = _PREFIX.sub("", _FOLLOWUP.sub("", clause))
    if _CONCEPT.search(body) or re.search(
        r"\b(?:difference between|definition of|how to)\b|ความต่าง|ความแตกต่าง|วิธี", body
    ):
        return None
    if _ACTION.search(body):
        if _DOWNLOADS_NAME.search(body) and _DESKTOP_COMMANDS.search(body):
            return PlanTool.DOWNLOADS_CONTROLS
        files = _FILES.search(body)
        metrics = _METRICS.search(body)
        if files and metrics:
            return None
        if files:
            return PlanTool.LIST_PROJECT_FILES
        if metrics:
            return PlanTool.SYSTEM_STATUS
    if _METRICS.search(body) and _LIVE_QUESTION.search(body):
        return PlanTool.SYSTEM_STATUS
    if _SHORT_METRICS.fullmatch(body):
        return PlanTool.SYSTEM_STATUS
    if body in {"system status", "gpu status", "สถานะเครื่อง", "สถานะระบบ"}:
        return PlanTool.SYSTEM_STATUS
    return None


def explicit_read_plan(
    message: str, catalog: PlanCatalog, selected_project: UUID | None
) -> Plan | None:
    text = " ".join(message.casefold().split())
    if _ACTION.search(text) and _COMPOUND_EFFECT.search(text) and not _NEGATION.search(text):
        return clarification(message)
    if (
        _DOWNLOADS_NAME.search(text)
        and _DESKTOP_COMMANDS.search(text)
        and (_ACTION.search(text) or _DOWNLOADS_QUESTION.search(text))
        and not _NEGATION.search(text)
        and not _UNSUPPORTED.search(text)
        and not _SEQUENCE.search(text)
    ):
        if (
            PlanTool.DOWNLOADS_CONTROLS not in catalog.tools
            or WorkerHint.LOCAL not in catalog.workers
        ):
            return clarification(message)
        plan = Plan(
            intent=PlanIntent.DOWNLOADS_CONTROLS,
            requires_clarification=False,
            steps=(
                PlanStep(
                    id="downloads",
                    tool=PlanTool.DOWNLOADS_CONTROLS,
                    worker_hint=WorkerHint.LOCAL,
                    instruction="Read known buttons and menus in the open Downloads window.",
                ),
            ),
        )
        return parse_plan(plan.model_dump_json(), catalog)
    clauses = _SEQUENCE.split(text, maxsplit=3)
    if len(clauses) > 3:
        return clarification(message)
    tools = [
        _read_tool(clause.removesuffix(" first").removesuffix("ก่อน").strip())
        for clause in clauses
    ]
    if _UNSUPPORTED.search(text) and (
        any(tools)
        or _ACTION.search(text)
        or _UNSUPPORTED.match(re.sub(r"^(?:please |ช่วย\s*)", "", text))
    ):
        return clarification(message)
    if all(tool is None for tool in tools):
        return None
    if _NEGATION.search(text):
        return None
    if any(tool not in catalog.tools for tool in tools) or len(set(tools)) != len(
        tools
    ):
        return clarification(message)

    mentions = set(_UUID.findall(text))
    if selected_project is not None:
        mentions.add(str(selected_project))
    project = next(iter(mentions)) if len(mentions) == 1 else None
    if PlanTool.LIST_PROJECT_FILES in tools and (
        _UNSELECTED.search(text)
        or project is None
        or project not in catalog.project_ids
    ):
        return clarification(message, project=True)

    steps: list[PlanStep] = []
    for clause, tool in zip(clauses, tools, strict=True):
        if tool == PlanTool.SYSTEM_STATUS:
            step = PlanStep(
                id="status",
                tool=tool,
                instruction="Read current computer metrics.",
                worker_hint=WorkerHint.LOCAL
                if _LOCAL.search(clause)
                else WorkerHint.AUTO,
                depends_on=(steps[-1].id,) if steps else (),
            )
        elif tool == PlanTool.LIST_PROJECT_FILES:
            step = PlanStep(
                id="files",
                tool=PlanTool.LIST_PROJECT_FILES,
                project_id=project,
                instruction="List the top-level entries of the approved project.",
                worker_hint=WorkerHint.LOCAL,
                depends_on=(steps[-1].id,) if steps else (),
            )
        else:
            step = PlanStep(
                id="downloads", tool=PlanTool.DOWNLOADS_CONTROLS,
                instruction="Read known buttons and menus in Downloads.",
                worker_hint=WorkerHint.LOCAL,
                depends_on=(steps[-1].id,) if steps else (),
            )
        steps.append(step)
    if any(step.worker_hint not in catalog.workers for step in steps):
        return clarification(message)
    plan = Plan(
        intent=PlanIntent.LIST_PROJECT_FILES
        if PlanTool.LIST_PROJECT_FILES in tools
        else PlanIntent.SYSTEM_STATUS if PlanTool.SYSTEM_STATUS in tools
        else PlanIntent.DOWNLOADS_CONTROLS,
        requires_clarification=False,
        # The planner presents the primary task first; dispatch honors the dependencies.
        steps=tuple(reversed(steps)),
    )
    return parse_plan(plan.model_dump_json(), catalog)
