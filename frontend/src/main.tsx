import { QueryClient, QueryClientProvider, useQuery } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Navigate, Route, Routes, useParams } from "react-router-dom";
import { api } from "./api";
import { Layout } from "./components/Layout";
import { Ask } from "./pages/Ask";
import "./index.css";
import { Home } from "./pages/Home";
import { Lexicon } from "./pages/Lexicon";
import { Library } from "./pages/Library";
import { Search } from "./pages/Search";
import { Reader } from "./pages/Reader";
import { Settings } from "./pages/Settings";
import { Setup } from "./pages/Setup";
import { Speakers } from "./pages/Speakers";
import { Themes } from "./pages/Themes";

/** Themes is in testing and off unless the server turns it on (RAG_THEMES=1). Old links lead to the Library. */
function ThemesWhenOn() {
  const { projectId = "" } = useParams();
  const features = useQuery({ queryKey: ["features"], queryFn: api.features, staleTime: Infinity });
  if (!features.data) return null;
  return features.data.themes ? <Themes /> : <Navigate to={`/p/${projectId}`} replace />;
}

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Home />} />
            <Route path="settings" element={<Settings />} />
            <Route path="setup" element={<Setup />} />
            <Route path="p/:projectId" element={<Library />} />
            <Route path="p/:projectId/ask" element={<Ask />} />
            <Route path="p/:projectId/search" element={<Search />} />
            <Route path="p/:projectId/lexicon" element={<Lexicon />} />
            <Route path="p/:projectId/themes" element={<ThemesWhenOn />} />
            <Route path="p/:projectId/i/:interviewId" element={<Reader />} />
            <Route path="p/:projectId/i/:interviewId/speakers" element={<Speakers />} />
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
