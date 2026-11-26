import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import Admin from "./pages/Admin";
import Chat from "./pages/Chat";
import Checkout from "./pages/Checkout";
import PhotoReview from "./pages/PhotoReview";
import Placeholder from "./pages/Placeholder";
import Properties from "./pages/Properties";
import Property from "./pages/Property";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route path="/" element={<Chat />} />
        <Route path="/properties" element={<Properties />} />
        <Route path="/property/:slug" element={<Property />} />
        <Route path="/checkout/:holdId" element={<Checkout />} />
        <Route path="/admin" element={<Admin />} />
        {import.meta.env.DEV && <Route path="/dev/photos" element={<PhotoReview />} />}
        <Route path="*" element={<Placeholder title="Page not found" />} />
      </Route>
    </Routes>
  );
}
