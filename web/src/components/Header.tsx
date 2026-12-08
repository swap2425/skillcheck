import type { MouseEvent } from "react";
import { RefreshCw } from "lucide-react";
import type { TabId } from "../types";
import { tabDefaultPath } from "../utils/router";

interface HeaderProps {
  activeTab: TabId;
  onTabChange: (t: TabId) => void;
  onRefresh?: () => void;
  refreshing?: boolean;
}

function isModifiedClick(e: MouseEvent<HTMLAnchorElement>): boolean {
  return e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0;
}

export function Header({
  activeTab,
  onTabChange,
  onRefresh,
  refreshing = false,
}: HeaderProps) {
  const tabs: { id: TabId; label: string }[] = [
    { id: "overview", label: "Overview" },
    { id: "benchmark", label: "Benchmark" },
    { id: "explore", label: "Explore" },
  ];

  return (
    <header className="app-header">
      <div className="wrap header-bar">
        <div className="brand-inline">
          <h1>
            <a
              href={tabDefaultPath("overview")}
              className="brand-link"
              onClick={(e) => {
                if (isModifiedClick(e)) return;
                e.preventDefault();
                onTabChange("overview");
              }}
            >
              skillcheck
            </a>
          </h1>
        </div>

        <nav className="tabs-inline" aria-label="Main">
          {tabs.map((t) => {
            const active = activeTab === t.id;
            return (
              <a
                key={t.id}
                href={tabDefaultPath(t.id)}
                aria-current={active ? "page" : undefined}
                className={`tab-btn ${active ? "active" : ""}`}
                onClick={(e) => {
                  if (isModifiedClick(e)) return;
                  e.preventDefault();
                  onTabChange(t.id);
                }}
              >
                {t.label}
              </a>
            );
          })}
        </nav>

        {onRefresh && <div className="header-actions">
          <button
            className="btn plain"
            onClick={onRefresh}
            disabled={refreshing}
            title="Reload live data"
            aria-label="Reload live data"
          >
            <RefreshCw size={14} className={refreshing ? "spin" : ""} />
          </button>
        </div>}
      </div>
    </header>
  );
}
