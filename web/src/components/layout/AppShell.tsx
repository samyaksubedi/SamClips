// components/layout/AppShell.tsx — the frame around every page:
// light sidebar grouped like "Clips / Grow / System" (active item = grey pill, live counts),
// a status card at the bottom, and a quiet top bar (page title left, theme + user pill right).
import {
  CalendarClock,
  ChartColumn,
  Compass,
  Pause,
  Play,
  Clapperboard,
  House,
  ListChecks,
  Moon,
  Palette,
  Radio,
  Settings as SettingsIcon,
  Sun,
  Target,
  Users,
  Video,
  WandSparkles,
  type LucideIcon,
} from 'lucide-react'
import { useTheme } from 'next-themes'
import type { ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from '@/components/ui/sidebar'
import { useControl, useOverview, useSetControl } from '@/hooks/queries'

type NavItem = { to: string; label: string; icon: LucideIcon }

// Navigation, grouped under small grey labels
const GROUPS: { label: string; items: NavItem[] }[] = [
  {
    label: 'Clips',
    items: [
      { to: '/', label: 'Home', icon: House },
      { to: '/review', label: 'Review', icon: Clapperboard },
      { to: '/videos', label: 'Videos', icon: Video },
      { to: '/live', label: 'Live', icon: Radio },
      { to: '/studio', label: 'Studio', icon: WandSparkles },
    ],
  },
  {
    label: 'Grow',
    items: [
      { to: '/creators', label: 'Creators', icon: Users },
      { to: '/campaigns', label: 'Campaigns', icon: Target },
      { to: '/discover', label: 'Discover', icon: Compass },
      { to: '/posting', label: 'Posting', icon: CalendarClock },
      { to: '/stats', label: 'Stats', icon: ChartColumn },
    ],
  },
  {
    label: 'System',
    items: [
      { to: '/jobs', label: 'Jobs', icon: ListChecks },
      { to: '/styles', label: 'Styles', icon: Palette },
      { to: '/settings', label: 'Settings', icon: SettingsIcon },
    ],
  },
]
const NAV = GROUPS.flatMap((g) => g.items)

/** Light/dark switch (next-themes adds/removes the `dark` class on <html>). */
function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme()
  const dark = resolvedTheme === 'dark'
  return (
    <Button variant="ghost" size="icon" className="rounded-full" onClick={() => setTheme(dark ? 'light' : 'dark')} aria-label="Toggle dark mode">
      {dark ? <Sun /> : <Moon />}
    </Button>
  )
}

/** Bottom-of-sidebar card: posting mode, live recordings, disk (like a small status widget). */
function StatusCard() {
  const { data: o } = useOverview()
  const { data: ctl } = useControl()
  const setControl = useSetControl()
  if (!o) return null
  const paused = !!ctl?.paused
  const rows = [
    // Worker heartbeat (core/control.py): is the background worker running at all?
    // No answer from /api/control (e.g. an older API still running) → "—", never a false "Stopped"
    {
      label: 'Worker',
      value: !ctl ? '—' : paused ? 'Paused' : ctl.worker_alive ? 'Running' : 'Stopped',
      tone: !ctl
        ? 'text-muted-foreground'
        : paused
          ? 'text-tint-orange-fg'
          : ctl.worker_alive
            ? 'text-tint-green-fg'
            : 'text-destructive',
    },
    { label: 'Posting', value: o.dry_run ? 'Dry run' : 'Live', tone: o.dry_run ? 'text-tint-orange-fg' : 'text-tint-green-fg' },
    { label: 'Recording', value: o.recording ? `${o.recording} stream${o.recording > 1 ? 's' : ''}` : 'Off', tone: o.recording ? 'text-tint-green-fg' : 'text-muted-foreground' },
    { label: 'Disk', value: `${Math.round(o.disk_free_gb)} GB free`, tone: 'text-muted-foreground' },
  ]
  return (
    <div className="bg-card rounded-2xl border p-3 text-xs group-data-[collapsible=icon]:hidden">
      <div className="mb-2 text-sm font-semibold">SamClips status</div>
      <div className="grid gap-1.5">
        {rows.map((r) => (
          <div key={r.label} className="flex items-center justify-between gap-2">
            <span className="text-muted-foreground">{r.label}</span>
            <span className={`font-medium ${r.tone}`}>{r.value}</span>
          </div>
        ))}
      </div>
      {/* Pause / resume everything (same as Telegram /pause /resume) */}
      <Button
        variant="secondary"
        size="sm"
        className="mt-3 w-full rounded-full"
        disabled={setControl.isPending || !ctl}
        onClick={() => setControl.mutate(paused ? 'resume' : 'pause')}
      >
        {paused ? <Play /> : <Pause />} {paused ? 'Resume' : 'Pause all'}
      </Button>
    </div>
  )
}

export function AppShell({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const { data: overview } = useOverview()
  const current = NAV.find((n) => (n.to === '/' ? pathname === '/' : pathname.startsWith(n.to)))

  // Small live counters next to nav items
  const badge: Record<string, number | undefined> = {
    '/review': overview?.pending_review || undefined,
    '/videos': overview?.videos_processing || undefined,
    '/jobs': overview?.jobs_waiting || undefined,
  }

  return (
    <SidebarProvider>
      <Sidebar collapsible="icon">
        <SidebarHeader>
          <div className="flex items-center gap-2 px-2 py-2">
            <div className="bg-primary text-primary-foreground grid size-8 place-items-center rounded-xl text-sm font-bold">S</div>
            <span className="text-[15px] font-semibold tracking-tight group-data-[collapsible=icon]:hidden">SamClips</span>
          </div>
        </SidebarHeader>
        <SidebarContent>
          {GROUPS.map((group) => (
            <SidebarGroup key={group.label}>
              <SidebarGroupLabel className="text-muted-foreground text-xs font-normal">{group.label}</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  {group.items.map((item) => (
                    <SidebarMenuItem key={item.to}>
                      <SidebarMenuButton
                        asChild
                        isActive={current?.to === item.to}
                        tooltip={item.label}
                        className="h-9 rounded-xl text-[15px] data-[active=true]:font-medium [&>svg]:size-[18px] [&>svg]:opacity-70"
                      >
                        <NavLink to={item.to}>
                          <item.icon />
                          <span>{item.label}</span>
                        </NavLink>
                      </SidebarMenuButton>
                      {badge[item.to] ? <SidebarMenuBadge className="rounded-full">{badge[item.to]}</SidebarMenuBadge> : null}
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          ))}
        </SidebarContent>
        <SidebarFooter className="p-3">
          <StatusCard />
        </SidebarFooter>
      </Sidebar>

      <SidebarInset className="bg-background">
        {/* Quiet top bar: page title left, theme + user pill right */}
        <header className="flex h-14 shrink-0 items-center gap-2 px-4 md:px-6">
          <SidebarTrigger className="-ml-1 rounded-full" />
          <h1 className="text-sm font-medium">{current?.label ?? 'SamClips'}</h1>
          <div className="ml-auto flex items-center gap-2">
            <ThemeToggle />
            <div className="bg-card flex items-center gap-2 rounded-full border py-1 pr-1 pl-3 text-sm font-medium">
              Samyak
              <span className="from-tint-orange-fg to-tint-purple-fg size-7 rounded-full bg-gradient-to-br" />
            </div>
          </div>
        </header>
        {/* Page content */}
        <main className="flex-1 px-4 pb-8 md:px-6">{children}</main>
      </SidebarInset>
    </SidebarProvider>
  )
}
