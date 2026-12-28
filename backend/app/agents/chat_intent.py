"""Recognize explicit local read requests without using conversation history."""

import re
from uuid import UUID

from app.schemas.plan import (
    Plan,
    PlanCatalog,
    PlanIntent,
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
_SEQUENCE = re.compile(r"\s*(?:[,]?\s+then\s+|แล้ว(?:ค่อย|จึง))\s*")
_NEGATION = re.compile(r"\b(?:don't|do not|never)\b|ห้าม|ไม่ต้อง|อย่า|ไม่ได้ขอให้")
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
    if re.search(
        r"\b(?:difference between|definition of|how to)\b|ความต่าง|ความแตกต่าง|วิธี", body
    ):
        return None
    if _ACTION.search(body):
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
    clauses = _SEQUENCE.split(text, maxsplit=1)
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
        else:
            step = PlanStep(
                id="files",
                tool=PlanTool.LIST_PROJECT_FILES,
                project_id=project,
                instruction="List the top-level entries of the approved project.",
                worker_hint=WorkerHint.LOCAL,
                depends_on=(steps[-1].id,) if steps else (),
            )
        steps.append(step)
    if any(step.worker_hint not in catalog.workers for step in steps):
        return clarification(message)
    plan = Plan(
        intent=PlanIntent.LIST_PROJECT_FILES
        if PlanTool.LIST_PROJECT_FILES in tools
        else PlanIntent.SYSTEM_STATUS,
        requires_clarification=False,
        # The planner presents the primary task first; dispatch honors the dependencies.
        steps=tuple(reversed(steps)),
    )
    return parse_plan(plan.model_dump_json(), catalog)
