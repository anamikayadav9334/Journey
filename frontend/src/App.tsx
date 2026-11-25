import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import Chat from "./pages/Chat";
import Placeholder from "./pages/Placeholder";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Chat />} />
        <Route path="/property/:slug" element={<Placeholder title="Property" />} />
        <Route path="/checkout/:holdId" element={<Placeholder title="Checkout" />} />
        <Route path="/admin" element={<Placeholder title="Admin dashboard" />} />
        <Route path="*" element={<Placeholder title="Page not found" />} />
      </Route>
    </Routes>
  );
}
