// components/PageHeader.tsx — the top of a page: big title, one-line description, actions on the right;
// and EmptyState: a centred tinted icon + message (+ optional action) for lists with nothing in them.
import type { ReactNode } from 'react'

export function PageHeader({ title, description, children }: { title: string; description?: ReactNode; children?: ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3 pt-2">
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="text-muted-foreground mt-1 max-w-3xl text-sm">{description}</p>}
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  )
}

export function EmptyState({ icon, title, hint, children }: { icon: ReactNode; title: string; hint?: ReactNode; children?: ReactNode }) {
  return (
    <div className="bg-card grid place-items-center gap-3 rounded-2xl border px-6 py-12 text-center">
      <span className="bg-tint-orange text-tint-orange-fg grid size-12 place-items-center rounded-full [&_svg]:size-5">{icon}</span>
      <div>
        <p className="font-medium">{title}</p>
        {hint && <p className="text-muted-foreground mt-0.5 text-sm">{hint}</p>}
      </div>
      {children}
    </div>
  )
}
