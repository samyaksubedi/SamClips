// components/CreatorAvatar.tsx — a creator's profile picture (cached by the backend at /avatars/<slug>.jpg),
// falling back to their initials when there's no picture or it fails to load.
import { Avatar, AvatarFallback, AvatarImage } from '@/components/ui/avatar'
import { cn } from '@/lib/utils'

/** "Kai Cenat" → "KC" */
function initials(name: string) {
  return name
    .split(/\s+/)
    .map((w) => w[0])
    .join('')
    .slice(0, 2)
    .toUpperCase()
}

export function CreatorAvatar({ name, src, className }: { name: string; src?: string | null; className?: string }) {
  return (
    <Avatar className={cn('size-10', className)}>
      {src && <AvatarImage src={src} alt={name} className="object-cover" />}
      <AvatarFallback className="text-sm font-semibold">{initials(name)}</AvatarFallback>
    </Avatar>
  )
}
