import { lazy, Suspense, useEffect } from "react";
import { PullIndicator } from "./components/PullIndicator";
import { EditionBanner } from "./components/EditionBanner";
import { SignInAgain } from "./components/SignInAgain";
import { Toast } from "./components/Toast";
import { BriefingScreen, ListScreen } from "./hub/Briefing";
import { CardMenu } from "./hub/CardMenu";
import { BottomBar } from "./hub/chrome";
import { HubContext, type Hub } from "./hub/context";
import { Home, SectionScreen } from "./hub/Home";
import { FollowingScreen } from "./hub/Following";
import { ForYouScreen, MoreScreen, SavedScreen, SearchScreen } from "./hub/Lists";
import { useRoute, type Route } from "./hub/route";
import { Story } from "./hub/Story";
import { ThreadScreen } from "./hub/Thread";
import { FilingsScreen } from "./hub/Filings";
import { TraderScreen, TradersScreen } from "./hub/Traders";
import { MatchScreen, WeekScreen } from "./hub/Week";
import { useHubState } from "./hub/useHubState";
import { useKeys } from "./hub/useKeys";
import { useDetailPanel } from "./hooks/useDetailPanel";
import { usePullToRefresh } from "./hooks/usePullToRefresh";
import { useToast } from "./hooks/useToast";
import { useIsMobile, useWide } from "./lib/hooks";
import { widthClass } from "./lib/layout";
import { useQueryClient } from "@tanstack/react-query";

const AllScreen = lazy(() => import("./hub/All").then((m) => ({ default: m.AllScreen })));
const panel = (name: "BlindspotsScreen" | "CatchUpScreen" | "OnThisDayScreen" | "TrendsScreen" | "StatsScreen" | "SettingsScreen") =>
  lazy(() => import("./hub/Panels").then((m) => ({ default: m[name] })));
const PANELS = {
  blindspots: panel("BlindspotsScreen"),
  catchup: panel("CatchUpScreen"),
  onthisday: panel("OnThisDayScreen"),
  trends: panel("TrendsScreen"),
  stats: panel("StatsScreen"),
  settings: panel("SettingsScreen"),
};

function Screen({ page }: { page: Route }) {
  switch (page.screen) {
    case "s": return <SectionScreen key={page.arg} name={page.arg} />;
    case "foryou": return <ForYouScreen />;
    case "following": return <FollowingScreen id={page.arg} />;
    case "thread": return <ThreadScreen key={page.arg} id={page.arg} />;
    case "saved": return <SavedScreen />;
    case "search": return <SearchScreen />;
    case "more": return <MoreScreen />;
    case "all": return <AllScreen />;
    case "briefing": return <BriefingScreen />;
    case "week": return <WeekScreen />;
    case "match": return <MatchScreen id={page.arg} />;
    case "list": return <ListScreen kind={page.arg} />;
    case "traders": return <TradersScreen tab={page.arg} />;
    case "trader": return <TraderScreen key={page.arg} id={page.arg} />;
    case "filings": return <FilingsScreen key={page.arg} query={page.arg} />;
  }
  const Panel = PANELS[page.screen as keyof typeof PANELS];
  return Panel ? <Panel /> : <Home />;
}

/** Notes what is opened and for how long, which "For you" learns from. */
function useDwell(hub: Hub, id: string | null) {
  const { openDetail, closeDetail } = useDetailPanel();
  const article = id ? hub.find(id) : undefined;
  useEffect(() => {
    if (article) openDetail(article);
    return () => closeDetail();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per story opened
  }, [article?.id]);
}

export default function App() {
  const { toast, showToast, dismissToast } = useToast();
  const hub = useHubState(showToast);
  const { page, story, list, closeStory } = useRoute();
  const queryClient = useQueryClient();
  const wide = useWide();
  const pull = usePullToRefresh(useIsMobile(), queryClient);
  useKeys(hub);
  useDwell(hub, story);

  // A search belongs to the search screen: leaving it stops loading every month.
  const { setSearch } = hub;
  useEffect(() => {
    if (page.screen !== "search") setSearch("");
  }, [page.screen, setSearch]);

  useEffect(() => {
    if (!story) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && closeStory();
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [story, closeStory]);

  return (
    <HubContext.Provider value={hub}>
      <div
        className="shell"
        onPointerDown={pull.onPullPointerDown}
        onPointerMove={pull.onPullPointerMove}
        onPointerUp={pull.endPull}
        onPointerCancel={pull.endPull}
      >
        <div className="notch" aria-hidden="true" />
        <SignInAgain />
        <EditionBanner />
        {pull.pullDistance > 0 && (
          <PullIndicator pullDistance={pull.pullDistance} threshold={pull.PULL_THRESHOLD} refreshing={pull.refreshing} />
        )}
        <main className={wide ? `wrap ${widthClass(page)}` : "wrap"} {...(story ? ({ inert: "" } as object) : {})}>
          <Suspense fallback={null}>
            <Screen page={page} />
          </Suspense>
        </main>
        {story && <Story id={story} list={list} onClose={closeStory} />}
        {hub.menu && <CardMenu key={hub.menu.id} article={hub.menu} />}
        <BottomBar screen={page.screen} />
        {toast && <Toast key={toast.key} message={toast.message} onUndo={toast.undo} onDismiss={dismissToast} />}
        <div aria-live="polite" role="status" className="sr-only">{toast?.message ?? ""}</div>
      </div>
    </HubContext.Provider>
  );
}
