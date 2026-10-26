import { NavLink, Route, Routes, useLocation } from 'react-router-dom';
import StatusBanner from './components/StatusBanner';
import { useAuth } from './hooks/useAuth';
import AccountPage from './pages/AccountPage';
import BlockPage from './pages/BlockPage';
import DealsPage from './pages/DealsPage';
import InsightsPage from './pages/InsightsPage';
import SearchPage from './pages/SearchPage';
import WatchlistPage from './pages/WatchlistPage';

export default function App() {
  const { user } = useAuth();
  const { pathname } = useLocation();
  return (
    <>
      <header className="topbar">
        <NavLink to="/" className="wordmark" end>
          <svg viewBox="0 0 32 32" aria-hidden="true">
            <path d="M3 15 16 5l13 10" fill="none" stroke="#3b5bdb" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
            <rect x="8" y="14" width="16" height="14" rx="2" fill="#cfe3ff" />
            <rect x="11" y="17" width="4" height="4" rx="1" fill="#3b5bdb" /><rect x="17" y="17" width="4" height="4" rx="1" fill="#3b5bdb" />
            <rect x="14" y="23" width="4" height="5" rx="1" fill="#3b5bdb" />
          </svg>
          RoofLens
        </NavLink>
        <nav aria-label="Main">
          <NavLink to="/" end>Search</NavLink>
          <NavLink to="/watchlist">Watchlist</NavLink>
          <NavLink to="/deals">Viewings &amp; offers</NavLink>
          <NavLink to="/insights">Insights</NavLink>
          <NavLink to="/account">{user ? user.display_name : 'Log in'}</NavLink>
        </nav>
      </header>
      <StatusBanner />
      <main className={pathname === '/' ? 'wide' : ''}>
        <Routes>
          <Route path="/" element={<SearchPage />} />
          <Route path="/blocks/:blockId" element={<BlockPage />} />
          <Route path="/watchlist" element={<WatchlistPage />} />
          <Route path="/deals" element={<DealsPage />} />
          <Route path="/insights" element={<InsightsPage />} />
          <Route path="/account" element={<AccountPage />} />
          <Route path="*" element={<p className="hint">This page doesn’t exist.</p>} />
        </Routes>
      </main>
      <footer className={pathname === '/' ? 'footer hidden' : 'footer'}>
        Resale prices from HDB via data.gov.sg. Maps and locations from OneMap.
      </footer>
    </>
  );
}
