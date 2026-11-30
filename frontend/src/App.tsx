import { Routes, Route, Navigate } from "react-router-dom";
import UploadPage from "./pages/Upload";
import ChatPage from "./pages/Chat";
import KnowledgeBase from "./pages/KnowledgeBase";
import DocumentDetail from "./pages/DocumentDetail";

export default function App() {
  return (
    <Routes>
      <Route path="/upload" element={<UploadPage />} />
      <Route path="/chat" element={<ChatPage />} />
      <Route path="/knowledge" element={<KnowledgeBase />} />
      <Route path="/knowledge/:id" element={<DocumentDetail />} />
      <Route path="*" element={<Navigate to="/upload" replace />} />
    </Routes>
  );
}
