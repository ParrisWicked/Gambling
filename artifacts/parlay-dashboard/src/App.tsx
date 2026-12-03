import { type ReactNode } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ErrorBoundary } from '@/components/error-boundary';
import { Toaster } from '@/components/ui/toaster';
import { TooltipProvider } from '@/components/ui/tooltip';
import NotFound from '@/pages/not-found';
import { Shell } from '@/components/shell';
import Overview from '@/pages/overview';
import Opportunities from '@/pages/opportunities';
import HistoryPage from '@/pages/history';
import SettingsPage from '@/pages/settings';
import Hedges from '@/pages/hedges';
import SheetPage from '@/pages/sheet';
import PositionsPage from '@/pages/positions';
import PromotionsPage from '@/pages/promotions';
import ScanPage from '@/pages/scan';
import { AuthProvider, AuthCacheBoundary, PrivateDashboard, Landing, SignInPage, SignUpPage } from '@/components/auth';
import {
  Route,
  Switch,
  useLocation,
  Router as WouterRouter,
} from 'wouter';

const queryClient = new QueryClient();

function Router() {
  return (
    <PrivateDashboard>
    {/* Keep the shared shell outside the boundary so it survives a page crash. */}
    <Shell>
    <RoutedErrorBoundary>
      <Switch>
        <Route path="/dashboard" component={Overview} />
        <Route path="/opportunities" component={Opportunities} />
        <Route path="/hedges" component={Hedges} />
        <Route path="/sheet" component={SheetPage} />
        <Route path="/positions" component={PositionsPage} />
        <Route path="/promotions" component={PromotionsPage} />
        <Route path="/history" component={HistoryPage} />
        <Route path="/settings" component={SettingsPage} />
        <Route path="/scan" component={ScanPage} />
        <Route component={NotFound} />
      </Switch>
    </RoutedErrorBoundary>
    </Shell>
    </PrivateDashboard>
  );
}

function RoutedErrorBoundary({ children }: { children: ReactNode }) {
  const [location] = useLocation();
  return <ErrorBoundary resetKey={location}>{children}</ErrorBoundary>;
}

function App() {
  return (
    <WouterRouter base={import.meta.env.BASE_URL.replace(/\/$/, '')}>
      <AuthProvider>
      <QueryClientProvider client={queryClient}>
      <AuthCacheBoundary />
      <TooltipProvider>
        <Switch>
          <Route path="/" component={Landing} />
          <Route path="/sign-in/*?" component={SignInPage} />
          <Route path="/sign-up/*?" component={SignUpPage} />
          <Route><Router /></Route>
        </Switch>
        <Toaster />
      </TooltipProvider>
      </QueryClientProvider>
      </AuthProvider>
    </WouterRouter>
  );
}

export default App;
