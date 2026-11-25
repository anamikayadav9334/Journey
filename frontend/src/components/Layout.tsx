import { NavLink, Outlet } from "react-router-dom";
import DemoBanner from "./DemoBanner";

const linkClass = ({ isActive }: { isActive: boolean }) =>
  `inline-flex min-h-[44px] items-center px-3 rounded-md ${
    isActive ? "text-accent font-semibold" : "text-ink/70 hover:text-ink"
  }`;

export default function Layout() {
  return (
    <div className="flex min-h-screen flex-col">
      <DemoBanner />
      <header className="flex items-center justify-between border-b border-ink/10 px-4 py-2">
        <span className="font-heading text-xl font-bold text-accent">Journey</span>
        <nav className="flex gap-1">
          <NavLink to="/" end className={linkClass}>Chat</NavLink>
          <NavLink to="/admin" className={linkClass}>Admin</NavLink>
        </nav>
      </header>
      <main className="flex-1 px-4 py-6">
        <Outlet />
      </main>
      <footer className="px-4 py-3 text-xs text-ink/60">Photos: Pexels · Illustrative only</footer>
    </div>
  );
}
