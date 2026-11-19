// pages/Styles.tsx — style layers (niche / creator) and the Viral Indexer playbooks.
// Read-only for now: layers are edited as JSON files or learned with `samclips index`.
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useTemplates } from '@/hooks/queries'

export function StylesPage() {
  const { data } = useTemplates()

  return (
    <div className="mx-auto grid max-w-5xl gap-4">
      <p className="text-muted-foreground text-sm">
        A clip’s look = default → niche layer → creator layer. Learn a style from real viral Shorts with{' '}
        <code className="bg-muted rounded px-1">uv run samclips index --creator NAME --channel @HANDLE</code>.
      </p>
      {(['niche', 'creator'] as const).map((kind) => (
        <section key={kind} className="grid gap-3">
          <h2 className="text-sm font-medium capitalize">{kind} layers</h2>
          {(data?.[kind] ?? []).map((layer) => (
            <Card key={layer.name}>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  {layer.name}
                  {/* Learned = written by the Viral Indexer (your templates folder) */}
                  <Badge variant="secondary">{layer.learned ? 'learned' : 'built-in'}</Badge>
                </CardTitle>
                <CardDescription className="truncate">{layer.file}</CardDescription>
              </CardHeader>
              <CardContent>
                {layer.playbook ? (
                  <pre className="bg-muted/50 rounded-md p-3 text-xs whitespace-pre-wrap">{layer.playbook}</pre>
                ) : (
                  <p className="text-muted-foreground text-sm">No playbook yet — run the Viral Indexer for this {kind}.</p>
                )}
              </CardContent>
            </Card>
          ))}
          {data && data[kind].length === 0 && <p className="text-muted-foreground text-sm">None yet.</p>}
        </section>
      ))}
    </div>
  )
}
