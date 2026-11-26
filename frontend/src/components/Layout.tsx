import { Link, NavLink, Outlet } from "react-router-dom";
import DemoBanner from "./DemoBanner";
import { LogoIcon, UserIcon } from "./Icons";

const nav = ({ isActive }: { isActive: boolean }) =>
  `inline-flex min-h-tap items-center px-1 no-underline ${isActive ? "font-bold text-accent-dark" : "font-medium"}`;

export default function Layout() {
  return (
    <div className="flex min-h-screen flex-col">
      <DemoBanner />
      <header className="flex flex-wrap items-center justify-between gap-4 border-b border-line bg-white px-4 py-2 sm:px-7">
        <Link to="/" className="flex items-center gap-3 text-ink no-underline hover:text-ink">
          <span className="flex h-[34px] w-[34px] items-center justify-center rounded-[10px] bg-accent text-white">
            <LogoIcon />
          </span>
          <span className="font-heading text-[22px] font-bold tracking-tight">Journey</span>
          <span className="rounded-full bg-sponsored-bg px-2 py-[3px] text-xs font-semibold text-sponsored">
            Demo · fake data
          </span>
        </Link>
        <nav aria-label="Main" className="flex flex-wrap items-center gap-5 text-sm">
          <NavLink to="/" end className={nav}>
            Chat
          </NavLink>
          <NavLink to="/properties" className={nav}>
            Properties
          </NavLink>
          <NavLink to="/admin" className={nav}>
            Admin dashboard
          </NavLink>
          <span className="hidden items-center gap-2 rounded-full border border-line px-2.5 py-1.5 text-muted md:flex">
            <UserIcon />
            <span>Demo Guest · +91 90000 00001</span>
          </span>
        </nav>
      </header>
      <main className="flex-1">
        <Outlet />
      </main>
      <footer className="px-4 py-3 text-xs text-muted sm:px-7">
        Illustrative photos from <a href="/static/properties/CREDITS.md">Pixabay (credits)</a> · Fictional
        properties and prices
      </footer>
    </div>
  );
}
