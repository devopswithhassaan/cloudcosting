import { Navigate, Outlet, Route, Routes } from "react-router";
import Navbar from "./components/Navbar";
import Dashboard from "./pages/Dashboard";
import ConnectAWS from "./pages/ConnectAWS";
import History from "./pages/History";
import Login from "./pages/Login";
import Report from "./pages/Report";
import Signup from "./pages/Signup";
import { Privacy, Terms } from "./pages/Legal";
import { useAuth } from "./AuthContext";

function ProtectedLayout() {
  const { loading, session } = useAuth();
  if (loading) return <div className="grid min-h-screen place-items-center text-sm text-slate-400">Loading secure workspace…</div>;
  if (!session) return <Navigate to="/login" replace />;
  return (
    <div className="min-h-screen">
      <Navbar />
      <main className="px-5 py-8 sm:px-8 lg:ml-72 lg:px-10 lg:py-10"><div className="mx-auto max-w-6xl"><Outlet /></div></main>
    </div>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/signup" element={<Signup />} />
      <Route path="/connect-aws" element={<ConnectAWS />} />
      <Route path="/terms" element={<Terms />} />
      <Route path="/privacy" element={<Privacy />} />
      <Route element={<ProtectedLayout />}>
        <Route path="/workspace" element={<Dashboard />} />
        <Route path="/report/:analysisId" element={<Report />} />
        <Route path="/history" element={<History />} />
      </Route>
      <Route path="*" element={<Navigate to="/workspace" replace />} />
    </Routes>
  );
}
