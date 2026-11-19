// main.tsx — app entry: global providers wrapped around <App/>.
//   ThemeProvider      light/dark (adds the `dark` class on <html>, follows the OS by default)
//   QueryClient        data fetching + caching (TanStack Query)
//   BrowserRouter      page URLs (/review, /videos, ...)
//   TooltipProvider    shadcn tooltips
//   Toaster            small notifications (approved, queued, errors)
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ThemeProvider } from 'next-themes'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router'
import { Toaster } from '@/components/ui/sonner'
import { TooltipProvider } from '@/components/ui/tooltip'
import App from './App.tsx'
import './index.css'

// Keep previous data on screen while refetching (no flashing loaders)
const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 2_000, refetchOnWindowFocus: true, placeholderData: (prev: unknown) => prev } },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <ThemeProvider attribute="class" defaultTheme="system" enableSystem disableTransitionOnChange>
      <QueryClientProvider client={queryClient}>
        <BrowserRouter>
          <TooltipProvider delayDuration={150}>
            <App />
            <Toaster richColors position="bottom-right" />
          </TooltipProvider>
        </BrowserRouter>
      </QueryClientProvider>
    </ThemeProvider>
  </StrictMode>,
)
