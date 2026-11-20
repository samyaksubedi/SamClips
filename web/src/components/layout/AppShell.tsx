// components/layout/AppShell.tsx — the frame around every page:
// collapsible sidebar (navigation + live counts), top bar (page title, theme switch), content area.
import { CalendarClock, Clapperboard, LayoutDashboard, ListChecks, Moon, Palette, Radio, Sun, Target, Users, Video } from 'lucide-react'
import { useTheme } from 'next-themes'
import type { ReactNode } from 'react'
import { NavLink, useLocation } from 'react-router'
import { Button } from '@/components/ui/button'
import { Separator } from '@/components/ui/separator'
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupContent,
  SidebarHeader,
  SidebarInset,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarProvider,
  SidebarTrigger,
} from '@/components/ui/sidebar'
import { useOverview } from '@/hooks/queries'

// Navigation entries (path, label, icon)
const NAV = [
  { to: '/', label: 'Overview', icon: LayoutDashboard },
  { to: '/review', label: 'Review', icon: Clapperboard },
  { to: '/videos', label: 'Videos', icon: Video },
  { to: '/live', label: 'Live', icon: Radio },
  { to: '/creators', label: 'Creators', icon: Users },
  { to: '/campaigns', label: 'Campaigns', icon: Target },
  { to: '/posting', label: 'Posting', icon: CalendarClock },
  { to: '/jobs', label: 'Jobs', icon: ListChecks },
  { to: '/styles', label: 'Styles', icon: Palette },
]

/** Light/dark switch (next-themes adds/removes the `dark` class on <html>). */
function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme()
  const dark = resolvedTheme === 'dark'
  return (
    <Button variant="ghost" size="icon" onClick={() => setTheme(dark ? 'light' : 'dark')} aria-label="Toggle dark mode">
      {dark ? <Sun /> : <Moon />}
    </Button>
  )
}

export function AppShell({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  const { data: overview } = useOverview()
  const current = NAV.find((n) => (n.to === '/' ? pathname === '/' : pathname.startsWith(n.to)))

  // Small live counters next to nav items
  const badge: Record<string, number | undefined> = {
    '/review': overview?.pending_review,
    '/videos': overview?.videos_processing || undefined,
    '/jobs': overview?.jobs_waiting || undefined,
  }

  return (
    <SidebarProvider>
      <Sidebar collapsible="icon">
        <SidebarHeader>
          <div className="flex items-center gap-2 px-2 py-1.5">
            <div className="bg-primary text-primary-foreground grid size-7 place-items-center rounded-md text-sm font-bold">
              S
            </div>
            <span className="font-semibold group-data-[collapsible=icon]:hidden">SamClips</span>
          </div>
        </SidebarHeader>
        <SidebarContent>
          <SidebarGroup>
            <SidebarGroupContent>
              <SidebarMenu>
                {NAV.map((item) => (
                  <SidebarMenuItem key={item.to}>
                    <SidebarMenuButton asChild isActive={current?.to === item.to} tooltip={item.label}>
                      <NavLink to={item.to}>
                        <item.icon />
                        <span>{item.label}</span>
                      </NavLink>
                    </SidebarMenuButton>
                    {badge[item.to] ? <SidebarMenuBadge>{badge[item.to]}</SidebarMenuBadge> : null}
                  </SidebarMenuItem>
                ))}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        </SidebarContent>
        <SidebarFooter>
          <p className="text-muted-foreground px-2 text-xs group-data-[collapsible=icon]:hidden">
            {overview ? `${overview.disk_free_gb} GB free` : ' '}
          </p>
        </SidebarFooter>
      </Sidebar>

      <SidebarInset>
        {/* Top bar */}
        <header className="flex h-14 shrink-0 items-center gap-2 border-b px-4">
          <SidebarTrigger className="-ml-1" />
          <Separator orientation="vertical" className="mr-2 data-[orientation=vertical]:h-4" />
          <h1 className="text-sm font-medium">{current?.label ?? 'SamClips'}</h1>
          <div className="ml-auto">
            <ThemeToggle />
          </div>
        </header>
        {/* Page content */}
        <main className="flex-1 p-4 md:p-6">{children}</main>
      </SidebarInset>
    </SidebarProvider>
  )
}
