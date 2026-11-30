import { useNavigate, useLocation } from "react-router-dom";
import { useEffect, useState } from "react";
import { NAV_ITEMS } from "../../constants";
import { getHealthStatus } from "../../services/api";

interface SidebarProps {
  statusText?: string;
}

export default function Sidebar({ statusText }: SidebarProps) {
  const navigate = useNavigate();
  const location = useLocation();
  const [health, setHealth] = useState<"checking" | "healthy" | "degraded" | "unavailable">("checking");
  useEffect(() => {
    let active = true;
    void getHealthStatus().then((status) => { if (active) setHealth(status); });
    return () => { active = false; };
  }, []);
  const healthText = { checking: "正在检查服务", healthy: "服务正常", degraded: "部分服务异常", unavailable: "无法连接服务" }[health];

  return (
    <aside className="app-sidebar">
      <div className="sidebar-logo">
        <div className="sidebar-logo-icon">O</div>
        <div>
          <span className="sidebar-logo-text">OmniMind</span>
          <span className="sidebar-logo-sub">条例知识问答平台</span>
        </div>
      </div>
      <nav className="sidebar-nav">
        {NAV_ITEMS.map((item) => (
          <div
            key={item.path}
            className={`sidebar-nav-item ${location.pathname === item.path || location.pathname.startsWith(item.path + "/") ? "active" : ""}`}
            onClick={() => navigate(item.path)}
          >
            {item.icon}
            {item.label}
          </div>
        ))}
      </nav>
      <div className="sidebar-footer">
        <div className="sidebar-status">
          <div className="sidebar-status-dot" style={{ background: health === "healthy" ? "#10b981" : health === "checking" ? "#9ca3af" : "#ef4444" }} />
          {healthText}{statusText ? ` · ${statusText}` : ""}
        </div>
      </div>
    </aside>
  );
}
