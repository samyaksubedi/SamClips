// App.tsx — routes: which page shows for which URL, all inside the app shell (sidebar + top bar).
import { Route, Routes } from 'react-router'
import { AppShell } from '@/components/layout/AppShell'
import { CampaignPage } from '@/pages/CampaignDetail'
import { CampaignsPage } from '@/pages/Campaigns'
import { DiscoverPage } from '@/pages/Discover'
import { CreatorPage } from '@/pages/CreatorDetail'
import { CreatorsPage } from '@/pages/Creators'
import { JobsPage } from '@/pages/Jobs'
import { PostingPage } from '@/pages/Posting'
import { LivePage } from '@/pages/Live'
import { OverviewPage } from '@/pages/Overview'
import { ReviewPage } from '@/pages/Review'
import { SettingsPage } from '@/pages/Settings'
import { StatsPage } from '@/pages/Stats'
import { StylesPage } from '@/pages/Styles'
import { StudioPage } from '@/pages/Studio'
import { StudioEditorPage } from '@/pages/StudioEditor'
import { VideosPage } from '@/pages/Videos'

export default function App() {
  return (
    <AppShell>
      <Routes>
        <Route path="/" element={<OverviewPage />} />
        <Route path="/review" element={<ReviewPage />} />
        <Route path="/videos" element={<VideosPage />} />
        <Route path="/live" element={<LivePage />} />
        {/* Studio: the manual editor (project list + editor) */}
        <Route path="/studio" element={<StudioPage />} />
        <Route path="/studio/:id" element={<StudioEditorPage />} />
        <Route path="/creators" element={<CreatorsPage />} />
        <Route path="/creators/:slug" element={<CreatorPage />} />
        <Route path="/campaigns" element={<CampaignsPage />} />
        <Route path="/discover" element={<DiscoverPage />} />
        <Route path="/campaigns/:id" element={<CampaignPage />} />
        <Route path="/posting" element={<PostingPage />} />
        <Route path="/stats" element={<StatsPage />} />
        <Route path="/jobs" element={<JobsPage />} />
        <Route path="/styles" element={<StylesPage />} />
        <Route path="/settings" element={<SettingsPage />} />
        {/* Unknown URL → overview */}
        <Route path="*" element={<OverviewPage />} />
      </Routes>
    </AppShell>
  )
}
