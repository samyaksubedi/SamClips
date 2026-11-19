// components/charts/ColumnChart.tsx — one series over time as columns (e.g. clips per day).
// Dataviz specs: one colour (slot 1) for every column, ≤24px wide, 4px rounded tops, square at
// the baseline, solid hairline gridlines, no legend (one series — the card title names it),
// hover tooltip per column, and a table twin in the card.
import { Bar, BarChart, CartesianGrid, XAxis, YAxis } from 'recharts'
import { ChartCard } from '@/components/charts/ChartCard'
import { ChartContainer, ChartTooltip, ChartTooltipContent, type ChartConfig } from '@/components/ui/chart'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { full, shortDay } from '@/lib/format'

type Point = { day: string; value: number }

type Props = {
  title: string
  description?: string
  /** Name of the measure, shown in the tooltip and the table header */
  valueName: string
  data: Point[]
  refreshing?: boolean
}

export function ColumnChart({ title, description, valueName, data, refreshing }: Props) {
  // shadcn chart config: maps the "value" key to a label + the first categorical colour
  const config = { value: { label: valueName, color: 'var(--chart-1)' } } satisfies ChartConfig

  const chart = (
    // Fixed height includes the x-axis band, so axis labels never get clipped
    <ChartContainer config={config} className="h-[220px] w-full">
      <BarChart data={data} margin={{ top: 8, right: 4, left: -16, bottom: 0 }}>
        {/* Recessive solid hairline grid, horizontal lines only */}
        <CartesianGrid vertical={false} stroke="var(--viz-grid)" strokeDasharray="0" />
        <XAxis
          dataKey="day"
          tickFormatter={shortDay}
          tickLine={false}
          axisLine={{ stroke: 'var(--viz-axis)' }}
          tick={{ fill: 'var(--viz-muted)', fontSize: 12 }}
          minTickGap={16}
        />
        <YAxis
          allowDecimals={false}
          tickLine={false}
          axisLine={false}
          tick={{ fill: 'var(--viz-muted)', fontSize: 12 }}
          className="tabular-nums"
          width={44}
        />
        {/* Hover: highlight band + tooltip with the exact value */}
        <ChartTooltip
          cursor={{ fill: 'var(--muted)', opacity: 0.6 }}
          content={<ChartTooltipContent labelFormatter={(v) => shortDay(String(v))} />}
        />
        <Bar dataKey="value" fill="var(--color-value)" radius={[4, 4, 0, 0]} maxBarSize={24} />
      </BarChart>
    </ChartContainer>
  )

  const table = (
    <div className="max-h-[220px] overflow-auto">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Day</TableHead>
            <TableHead className="text-right">{valueName}</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {/* Newest first in the table */}
          {[...data].reverse().map((p) => (
            <TableRow key={p.day}>
              <TableCell>{shortDay(p.day)}</TableCell>
              <TableCell className="text-right tabular-nums">{full(p.value)}</TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )

  return <ChartCard title={title} description={description} chart={chart} table={table} refreshing={refreshing} />
}
