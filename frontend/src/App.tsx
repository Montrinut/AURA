import { useEffect, useState, type FormEvent } from 'react'
import { ApiError, AuraApi } from './api'
import { WorkspacePages, type TasksView } from './pages/WorkspacePages'
import { SettingsPage } from './pages/SettingsPage'
import { Icon, Rings, type IconName } from './components/icons'
import { Note } from './components/ui'

const sections = [
  { id: 'chat', label: 'แชต', english: 'Chat', icon: 'chat' },
  { id: 'tasks', label: 'งาน', english: 'Tasks', icon: 'tasks' },
  { id: 'resources', label: 'ทรัพยากร', english: 'Resources', icon: 'resources' },
  { id: 'settings', label: 'ตั้งค่า', english: 'Settings', icon: 'settings' },
] as const satisfies readonly { id: string; label: string; english: string; icon: IconName }[]

type Section = (typeof sections)[number]['id']
type Theme = 'light' | 'dark'
type Session = 'checking' | 'unavailable' | 'unpaired' | 'paired'
const THEME_KEY = 'aura.theme'

function initialTheme(): Theme {
  if (typeof window === 'undefined') return 'light'
  try {
    const stored = window.localStorage.getItem(THEME_KEY)
    if (stored === 'light' || stored === 'dark') return stored
  } catch {
    // Theme selection also works when browser storage is unavailable.
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

export function PairingForm({ error, pending, onPair }: {
  error: string
  pending: boolean
  onPair: (code: string) => Promise<void>
}) {
  const [code, setCode] = useState('')

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const submitted = code.trim()
    if (pending || !submitted) return
    setCode('')
    void onPair(submitted)
  }

  return (
    <div className="pair in">
      <div className="name" aria-hidden="true"><Rings />AURA</div>
      <section className="pair-card" aria-labelledby="pair-title">
        <h1 id="pair-title">จับคู่กับเครื่องโฮสต์</h1>
        <p id="pair-help" className="muted">ใช้รหัสจับคู่แบบใช้ครั้งเดียวจากคอนโซล AURA บนเครื่องโฮสต์</p>
        <form onSubmit={submit}>
          <label htmlFor="pair-code">รหัสจับคู่</label>
          <input
            className="field"
            id="pair-code"
            name="code"
            type="password"
            autoComplete="one-time-code"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={64}
            placeholder="กรอกรหัสจากเครื่องโฮสต์"
            required
            aria-describedby={error ? 'pair-help pair-error' : 'pair-help'}
            value={code}
            onChange={(event) => setCode(event.target.value)}
          />
          {error && <Note tone="bad" role="alert"><span id="pair-error">{error}</span></Note>}
          <button className="btn fill" type="submit" disabled={pending || !code.trim()}>
            {pending ? 'กำลังจับคู่…' : 'จับคู่'}
          </button>
        </form>
      </section>
    </div>
  )
}

export function WorkspaceShell({ section, onSection, onLogout, pending, error, api }: {
  section: Section
  onSection: (section: Section) => void
  onLogout: () => Promise<void>
  pending: boolean
  error: string
  api?: AuraApi
}) {
  const active = sections.find((item) => item.id === section)!
  const [tasksView, setTasksView] = useState<TasksView>('list')
  const [taskId, setTaskId] = useState<string | null>(null)

  function openTasks(view: TasksView) {
    setTasksView(view)
    onSection('tasks')
  }

  function openTask(id: string) {
    setTaskId(id)
    openTasks('detail')
  }
  const index = sections.findIndex((item) => item.id === section)
  return (
    <>
      <main className="main" id="main-content">
        <div className="head">
          <h1>{active.label}</h1>
          <span className="dim" lang="en">{active.english}</span>
        </div>
        {section === 'settings' ? (
          <div className="stack in">
            {api && <SettingsPage api={api} />}
            <section className="card" aria-labelledby="session-title">
              <h2 id="session-title">เซสชันอุปกรณ์</h2>
              <p className="muted">อุปกรณ์นี้จับคู่กับเครื่องโฮสต์แล้ว</p>
              {error && <Note tone="bad" role="alert">{error}</Note>}
              <div className="toolbar" style={{ marginTop: 14 }}>
                <button className="btn" disabled={pending} onClick={() => void onLogout()}>
                  {pending ? 'กำลังออกจากระบบ…' : 'ออกจากระบบ'}
                </button>
              </div>
            </section>
          </div>
        ) : api ? (
          <WorkspacePages section={section} api={api} tasksView={tasksView} taskId={taskId}
            onOpenTask={openTask} onTasksView={openTasks} />
        ) : (
          <div className="state"><b>ยังไม่เปิดใช้งานส่วนนี้</b></div>
        )}
      </main>
      <nav className="tabs" aria-label="เมนูหลัก" style={{ '--i': index } as React.CSSProperties}>
        {sections.map((item) => (
          <button
            type="button"
            key={item.id}
            aria-current={section === item.id ? 'page' : undefined}
            onClick={() => item.id === 'tasks' ? openTasks('list') : onSection(item.id)}
          >
            {item.label}
            <span lang="en">{item.english}</span>
            <Icon name={item.icon} />
          </button>
        ))}
      </nav>
    </>
  )
}

export default function App() {
  const [session, setSession] = useState<Session>('checking')
  const [theme, setTheme] = useState<Theme>(initialTheme)
  const [section, setSection] = useState<Section>('chat')
  const [checkAttempt, setCheckAttempt] = useState(0)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [api] = useState(() => new AuraApi(() => {
    setError('เซสชันหมดอายุแล้ว กรุณาจับคู่ใหม่')
    setSession('unpaired')
  }))

  useEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])

  function toggleTheme() {
    const next = theme === 'light' ? 'dark' : 'light'
    setTheme(next)
    try { window.localStorage.setItem(THEME_KEY, next) } catch {
      // Keeping the current theme in memory is sufficient.
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    void api.restoreSession(controller.signal).then(
      () => { if (!controller.signal.aborted) setSession('paired') },
      (failure: unknown) => {
        if (controller.signal.aborted) return
        setSession(failure instanceof ApiError && failure.status === 401 ? 'unpaired' : 'unavailable')
      },
    )
    return () => controller.abort()
  }, [api, checkAttempt])

  useEffect(() => {
    if (session !== 'paired') return
    const controller = new AbortController()
    function checkOnReturn() {
      if (document.visibilityState === 'visible') {
        // A 401 resets the session through the API client. Network failure can be transient.
        void api.restoreSession(controller.signal).catch(() => undefined)
      }
    }
    document.addEventListener('visibilitychange', checkOnReturn)
    return () => {
      controller.abort()
      document.removeEventListener('visibilitychange', checkOnReturn)
    }
  }, [api, session])

  async function pair(code: string) {
    setPending(true)
    setError('')
    try {
      await api.pair(code)
      setSection('chat')
      setSession('paired')
    } catch (failure) {
      setError(failure instanceof ApiError && (failure.status === 401 || failure.status === 400)
        ? 'รหัสไม่ถูกต้องหรือหมดอายุ ลองใช้รหัสใหม่จากเครื่องโฮสต์'
        : 'จับคู่ไม่สำเร็จ กรุณาตรวจสอบว่าเครื่องโฮสต์ทำงานอยู่แล้วลองอีกครั้ง')
    } finally {
      setPending(false)
    }
  }

  async function logout() {
    setPending(true)
    setError('')
    try {
      await api.logout()
      setSession('unpaired')
    } catch (failure) {
      if (!(failure instanceof ApiError && failure.status === 401)) {
        setError('ออกจากระบบไม่สำเร็จ กรุณาลองอีกครั้ง')
      }
    } finally {
      setPending(false)
    }
  }

  return (
    <div className={`app-frame${session === 'paired' ? '' : ' solo'}`} data-theme={theme}>
      <a className="skip-link" href="#main-content">ข้ามไปยังเนื้อหา</a>
      <header className="top">
        <div className="logo" aria-label="AURA"><Rings />AURA</div>
        <button
          type="button"
          className="theme-btn"
          aria-label="โหมดมืด"
          aria-pressed={theme === 'dark'}
          onClick={toggleTheme}
        >
          <Icon name={theme === 'dark' ? 'moon' : 'sun'} />
          โหมดมืด
        </button>
      </header>
      {session === 'paired' ? (
        <WorkspaceShell
          section={section}
          onSection={setSection}
          onLogout={logout}
          pending={pending}
          error={error}
          api={api}
        />
      ) : (
        <main className="main" id="main-content">
          {session === 'checking' && <p className="ld" role="status"><Rings />กำลังตรวจสอบเซสชัน…</p>}
          {session === 'unavailable' && (
            <section className="pair-card" style={{ margin: '0 auto' }}>
              <h1>เชื่อมต่อเครื่องโฮสต์ไม่ได้</h1>
              <p className="muted">ตรวจสอบว่า AURA บนเครื่องโฮสต์ทำงานอยู่ แล้วลองใหม่</p>
              <button className="btn fill" onClick={() => {
                setSession('checking')
                setCheckAttempt(checkAttempt + 1)
              }}>ลองใหม่</button>
            </section>
          )}
          {session === 'unpaired' && <PairingForm error={error} pending={pending} onPair={pair} />}
        </main>
      )}
    </div>
  )
}
