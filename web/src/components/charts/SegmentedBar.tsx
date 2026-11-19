// components/charts/SegmentedBar.tsx — one whole split into parts (share of screen time per layout).
// Dataviz "tall segmented bar": 28px tall, 2px surface gap between parts, 4px corners, share printed
// inside a part only when it fits, legend in block order (names, no repeated numbers), hover/focus
// tooltip with name + amount + share, and a table twin.
// Colours follow the LAYOUT (fixed slot per layout id), never its rank, so filtering never repaints.
import { ChartCard } from '@/components/charts/ChartCard'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { duration, LAYOUTS } from '@/lib/format'

type Part = { key: string; value: number }

// Fixed colour slot per layout id (identity → colour). Unknown layouts fall back to slot 5.
const SLOT: Record<string, number> = { facecam_split: 1, face_track: 2, fit_blur: 3, dual: 4, center_crop: 5 }
// Label ink inside a fill: white, except near-black on light-mode yellow (slot 4) — per the palette spec
const INK: Record<number, string> = { 4: 'text-[#0b0b0b] dark:text-white' }

type Props = { title: string; description?: string; parts: Part[]; refreshing?: boolean }

export function SegmentedBar({ title, description, parts, refreshing }: Props) {
  const total = parts.reduce((sum, p) => sum + p.value, 0)
  // Parts at zero draw nothing
  const shown = parts.filter((p) => p.value > 0)
  const share = (v: number) => (total ? (v / total) * 100 : 0)

  const chart =
    total === 0 ? (
      <p className="text-muted-foreground py-6 text-sm">No rendered clips yet.</p>
    ) : (
      <div className="space-y-4 py-2">
        {/* The bar: flex row, 2px gap shows the surface between parts */}
        <div className="flex h-7 w-full gap-[2px]" role="img" aria-label={`${title}: ${shown.map((p) => `${LAYOUTS[p.key] ?? p.key} ${share(p.value).toFixed(0)}%`).join(', ')}`}>
          {shown.map((p) => {
            const slot = SLOT[p.key] ?? 5
            const pct = share(p.value)
            return (
              <Tooltip key={p.key}>
                <TooltipTrigger asChild>
                  <div
                    tabIndex={0}
                    className={`flex items-center rounded-[4px] px-2 text-xs font-medium text-white outline-none focus-visible:ring-2 focus-visible:ring-ring ${INK[slot] ?? ''}`}
                    style={{ width: `${pct}%`, background: `var(--chart-${slot})` }}
                  >
                    {/* Print the share only if the part is wide enough to hold it */}
                    {pct >= 9 ? `${pct.toFixed(0)}%` : null}
                  </div>
                </TooltipTrigger>
                <TooltipContent>
                  {LAYOUTS[p.key] ?? p.key}: {duration(p.value)} ({pct.toFixed(1)}%)
                </TooltipContent>
              </Tooltip>
            )
          })}
        </div>
        {/* Legend: names in block order, swatch beside text (text stays in normal ink) */}
        <ul className="text-muted-foreground flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {shown.map((p) => (
            <li key={p.key} className="flex items-center gap-2">
              <span className="size-2.5 rounded-[2px]" style={{ background: `var(--chart-${SLOT[p.key] ?? 5})` }} />
              {LAYOUTS[p.key] ?? p.key}
            </li>
          ))}
        </ul>
      </div>
    )

  const table = (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>Layout</TableHead>
          <TableHead className="text-right">Screen time</TableHead>
          <TableHead className="text-right">Share</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {shown.map((p) => (
          <TableRow key={p.key}>
            <TableCell>{LAYOUTS[p.key] ?? p.key}</TableCell>
            <TableCell className="text-right tabular-nums">{duration(p.value)}</TableCell>
            <TableCell className="text-right tabular-nums">{share(p.value).toFixed(1)}%</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  )

  return <ChartCard title={title} description={description} chart={chart} table={table} refreshing={refreshing} />
}
