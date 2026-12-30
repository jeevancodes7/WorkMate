import { useEffect } from 'react';
import { Routes, Route, Navigate } from 'react-router-dom';
import LoadingSpinner from './components/common/LoadingSpinner';
import ChatPage from './pages/ChatPage';
import { useAuthStore } from './store/authStore';

export default function App() {
  const { user, failed, load } = useAuthStore();

  useEffect(() => {
    void load();
  }, [load]);

  if (failed) {
    return (
      <div className="page-state">
        <h1 className="page-state__title">Cannot reach WorkMate</h1>
        <p className="page-state__body">Check that the backend services are running.</p>
        <button type="button" className="btn btn--primary" onClick={() => void load()}>
          Try again
        </button>
      </div>
    );
  }
  if (!user) return <LoadingSpinner variant="page" label="Loading…" />;

  return (
    <Routes>
      <Route path="/chat" element={<ChatPage />} />
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  );
}
