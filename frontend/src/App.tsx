import { useRef, useState } from "react";
import { IS_STATIC_MODE } from "./api/client";
import { AppFooter } from "./components/app/AppFooter";
import { FilterSheet } from "./components/app/FilterSheet";
import { LoadError, LoadingSkeleton, ReadingProgressBar } from "./components/app/FeedStatus";
import { LazyDetailPanel, LazyPrefsPanel, LazyStatsPanel } from "./components/app/LazyPanels";
import { LoadOlder } from "./components/app/LoadOlder";
import { ModeToolbar } from "./components/app/ModeToolbar";
import { NicheFilterRow, TagFilterRow } from "./components/app/NicheTagFilters";
import { PullIndicator } from "./components/app/PullIndicator";
import { SignInAgain } from "./components/app/SignInAgain";
import { DesktopToolbar, MobileSearch } from "./components/app/SearchToolbars";
import { BatchBar } from "./components/BatchBar";
import { BottomNav } from "./components/BottomNav";
import { Toast } from "./components/Toast";
import { BlindspotPanel } from "./components/BlindspotPanel";
import { CategoryBar } from "./components/CategoryBar";
import { KPIStrip } from "./components/KPIStrip";
import { OnboardingSheet } from "./components/OnboardingSheet";
import { OnThisDay } from "./components/OnThisDay";
import { WeekendCatchUp } from "./components/WeekendCatchUp";
import { TieredFeed } from "./components/TieredFeed";
import { TrendsStrip } from "./components/TrendsStrip";
import { orderedCategories } from "./lib/categories";
import { useIsMobile, useIsTouch } from "./lib/hooks";
import { mutedByPersonal } from "./lib/personal";
import { isMuted, usePrefs } from "./lib/prefs";
import { sendTap } from "./lib/taps";
import { useArticlesData } from "./hooks/useArticlesData";
import { useCategoryFilters } from "./hooks/useCategoryFilters";
import { useDebouncedValue } from "./hooks/useDebouncedValue";
import { useLastVisit } from "./hooks/useLastVisit";
import { usePersonal } from "./hooks/usePersonal";
import { useToast } from "./hooks/useToast";
import { useReadingStreak } from "./hooks/useReadingStreak";
import { useReadSaveTracking } from "./hooks/useReadSaveTracking";
import { useBatchOperations } from "./hooks/useBatchOperations";
import { useDetailPanel } from "./hooks/useDetailPanel";
import { useForYouRanking } from "./hooks/useForYouRanking";
import { useReadingProgress } from "./hooks/useReadingProgress";
import { useKeyboardNav } from "./hooks/useKeyboardNav";
import { usePullToRefresh } from "./hooks/usePullToRefresh";
import { useOnboarding } from "./hooks/useOnboarding";
import type { Article } from "./types";

export default function App() {
  const [search, setSearch] = useState("");
  const debouncedSearch = useDebouncedValue(search, 300);
  // Static mode (the demo and the private site) defaults to today-only so the
  // first paint loads just today's cards; the local dashboard starts on
  // everything. Either way "Today only" can be toggled off.
  const [todayOnly, setTodayOnly] = useState(IS_STATIC_MODE);
  const [compact, setCompact] = useState(false);
  const [hideRead, setHideRead] = useState(false);
  const [filterSheet, setFilterSheet] = useState(false);
  const [prefsOpen, setPrefsOpen] = useState(false);
  const [statsOpen, setStatsOpen] = useState(false);
  const lastVisit = useLastVisit();
  const searchRef = useRef<HTMLInputElement>(null);
  const searchMRef = useRef<HTMLInputElement>(null);

  const isMobile = useIsMobile();
  const isTouch = useIsTouch();

  const [prefs, updatePrefs, replacePrefs] = usePrefs();
  const personal = usePersonal();

  const {
    profile, stats, meta, trendsData, articlesData, isLoading, error,
    isServerSearch, allArticles, historicalArticles, showing, total, truncated, queryClient,
    hasOlder, loadingOlder, loadOlder, memories,
  } = useArticlesData(todayOnly, debouncedSearch);

  const title = profile?.dashboard_title ?? "Signal Harvester";

  // Latest loaded articles, for id->article lookups in event handlers.
  const articlesDataRef = useRef<Article[]>([]);
  articlesDataRef.current = allArticles;

  const { toast, showToast, dismissToast } = useToast();
  const { streak, recordRead } = useReadingStreak();
  const { readIds, savedIds, toggleRead, toggleSave, toggleReadTracked, toggleSaveTracked } =
    useReadSaveTracking(articlesDataRef, showToast, recordRead);

  // Latest readIds without making the For You order recompute on every toggle.
  const readIdsRef = useRef(readIds);
  readIdsRef.current = readIds;

  const {
    category, subcategory, setSubcategory, selectCategory,
    categoryCounts, subcategoryCounts, subcategoryOptions,
    selectedTags, setSelectedTags, toggleTag, nicheFilter, setNicheFilter, tagFilteredArticles,
  } = useCategoryFilters(allArticles);

  const {
    showSavedOnly, setShowSavedOnly, flatArticles, clusterMembers,
    readProgress, todayUnreadCount, topTags,
  } = useReadingProgress(allArticles, tagFilteredArticles, isServerSearch, search, savedIds, readIds, trendsData);

  const { batchMode, setBatchMode, selectedIds, setSelectedIds, toggleSelect, batchMarkRead, batchSave, batchMute, exitBatch } =
    useBatchOperations(readIds, savedIds, toggleRead, toggleSave, flatArticles, prefs, updatePrefs, showToast);

  const { detailArticle, setDetailArticle, openDetail, closeDetail, openedIdsRef } = useDetailPanel();

  const { sortMode, setSortMode, briefMode, setBriefMode, forYouOrderFn, activateForYou, muteArticle, whyRanked } =
    useForYouRanking(prefs, updatePrefs, readIds, readIdsRef, articlesDataRef, detailArticle, setDetailArticle, showToast);

  const { showOnboarding, completeOnboarding } = useOnboarding(updatePrefs);

  const { focusedId } = useKeyboardNav(
    flatArticles, batchMode, setBatchMode, setSelectedIds,
    toggleSaveTracked, toggleReadTracked, openDetail, searchRef,
  );

  const { pullDistance, refreshing, PULL_THRESHOLD, onPullPointerDown, onPullPointerMove, endPull } =
    usePullToRefresh(isMobile, queryClient);

  // Mobile forces compact cards; the toggle only exists on desktop.
  const effectiveCompact = compact || isMobile;
  // Inside a niche view, tiers merge into one ranked list — that's the
  // whole point (a T3 soccer story should be able to outrank a T1 story
  // about something else once you've narrowed to "soccer"), rather than
  // the niche just narrowing the same T1/T2/T3-separated Tiered layout.
  // Reuses the existing For You ranking/rendering path rather than a new
  // sort — forYouOrderFn scores whatever list it's handed, niche-filtered
  // or not.
  const feedMode = nicheFilter ? "foryou" : sortMode;
  // ── Personalization ────────────────────────────────────────────────────────
  const orderedCats = orderedCategories(prefs.categoryOrder);
  const isMutedFn = (a: Article) =>
    isMuted(a, prefs) || (personal !== null && mutedByPersonal(a, personal));
  // The tap is already queued by the panel; this hides nothing itself, it offers the undo.
  const muteSource = (a: Article) => {
    setDetailArticle(null);
    showToast(`Muted ${a.feed_name}`, () => sendTap("unmute_source", a.id, a.feed_name));
  };
  const lowInterestFn = (a: Article) => (prefs.categoryInterest[a.category ?? ""] ?? "normal") === "low";

  const countLabel = articlesData
    ? truncated
      ? `showing ${showing.toLocaleString()} of ${total.toLocaleString()} articles`
      : `${total.toLocaleString()} articles`
    : "";
  const clearTags = () => setSelectedTags(new Set());

  return (
    <div
      className="min-h-screen bg-neutral-950 text-neutral-100 pt-[env(safe-area-inset-top)]"
      onPointerDown={onPullPointerDown}
      onPointerMove={onPullPointerMove}
      onPointerUp={endPull}
      onPointerCancel={endPull}
    >
      <SignInAgain />

      {pullDistance > 0 && (
        <PullIndicator pullDistance={pullDistance} threshold={PULL_THRESHOLD} refreshing={refreshing} />
      )}

      {/* Trends strip (collapsible) */}
      {trendsData && <TrendsStrip trends={trendsData} />}

      <main className="max-w-7xl mx-auto px-4 py-6 sm:pb-6 pb-24" role="main">
        {/* Category navigation */}
        {allArticles.length > 0 && (
          <CategoryBar
            categories={orderedCats}
            counts={categoryCounts}
            selected={category}
            onSelect={selectCategory}
          />
        )}

        {/* Subcategory navigation — only when the selected category actually
            has 2+ distinct subcategories; a bar with one option is noise. */}
        {category && subcategoryOptions.length > 1 && (
          <CategoryBar
            categories={subcategoryOptions}
            counts={subcategoryCounts}
            selected={subcategory}
            onSelect={setSubcategory}
          />
        )}

        <NicheFilterRow niches={profile?.niches} nicheFilter={nicheFilter} onSelect={setNicheFilter} />

        <TagFilterRow topTags={topTags} selectedTags={selectedTags} onClear={clearTags} onToggle={toggleTag} />

        <DesktopToolbar
          search={search}
          onSearch={setSearch}
          searchRef={searchRef}
          todayOnly={todayOnly}
          onTodayOnly={setTodayOnly}
          compact={compact}
          onCompact={setCompact}
          hideRead={hideRead}
          onHideRead={setHideRead}
          showSavedOnly={showSavedOnly}
          setShowSavedOnly={setShowSavedOnly}
          savedCount={savedIds.size}
          countLabel={countLabel}
        />

        <MobileSearch search={search} onSearch={setSearch} searchRef={searchMRef} />

        {/* Keyboard hint — non-touch only */}
        {!isTouch && (
          <p className="text-xs text-neutral-700 mb-3">
            j/k navigate · 1/2/3 jump tier · Enter open · s save · r read · d detail · x select · / search
          </p>
        )}

        <ModeToolbar
          sortMode={sortMode}
          setSortMode={setSortMode}
          briefMode={briefMode}
          setBriefMode={setBriefMode}
          activateForYou={activateForYou}
          batchMode={batchMode}
          setBatchMode={setBatchMode}
          clearSelection={() => setSelectedIds(new Set())}
          onOpenStats={() => setStatsOpen(true)}
          onOpenPrefs={() => setPrefsOpen(true)}
        />

        {/* Feed */}
        {isLoading && <LoadingSkeleton />}

        {error !== null && error !== undefined && <LoadError />}

        {/* Reading progress bar */}
        {articlesData && readProgress.total > 0 && (
          <ReadingProgressBar read={readProgress.read} total={readProgress.total} />
        )}

        {/* On This Day: T1 memories from 7/30 days ago. Uses historicalArticles
            (not tagFilteredArticles) — a "memory" feature ignoring the
            current category filter is more useful than an empty section
            every time a filter happens to be active. */}
        {articlesData && sortMode === "tiered" && !briefMode && (
          <OnThisDay articles={historicalArticles} memories={memories} onOpen={openDetail} />
        )}

        {/* Blindspots: only shown in the main tiered view, not brief/For You —
            those are already curated/ranked subsets where "only 1 source"
            framing doesn't add the same signal. Same historicalArticles
            source as OnThisDay above, for the same reason (7-day window
            shouldn't be starved to "today" by the static-mode default). */}
        {articlesData && sortMode === "tiered" && !briefMode && !nicheFilter && (
          <BlindspotPanel articles={historicalArticles} onOpen={openDetail} />
        )}

        {/* Weekend catch-up: Sunday-only, unread high-social T2/T3 from the
            past week — see WeekendCatchUp's own doc comment for why this is
            a frontend panel rather than the Discord digest line the
            original proposal described (read state is client-side only). */}
        {articlesData && sortMode === "tiered" && !briefMode && !nicheFilter && (
          <WeekendCatchUp articles={historicalArticles} readIds={readIds} onOpen={openDetail} />
        )}

        {articlesData && (
          <TieredFeed
            articles={tagFilteredArticles}
            search={search}
            skipSearchFilter={isServerSearch}
            briefMode={briefMode}
            newSince={lastVisit}
            onExitBriefMode={() => setBriefMode(false)}
            compact={effectiveCompact}
            mode={feedMode}
            batchMode={batchMode}
            selectedIds={selectedIds}
            forYouOrder={forYouOrderFn}
            isMuted={isMutedFn}
            lowInterest={lowInterestFn}
            readIds={readIds}
            savedIds={savedIds}
            hideRead={hideRead}
            showSavedOnly={showSavedOnly}
            focusedId={focusedId}
            onDetail={openDetail}
            onToggleSave={toggleSaveTracked}
            onToggleRead={toggleReadTracked}
            onToggleSelect={toggleSelect}
            openedIdsRef={openedIdsRef}
            statsSlot={stats ? <KPIStrip stats={stats} title={title} meta={meta ?? null} streak={streak} inline /> : undefined}
          />
        )}

        {articlesData && hasOlder && <LoadOlder loading={loadingOlder} onLoad={loadOlder} />}
      </main>

      <AppFooter profile={profile} />

      {/* First-visit topic picker */}
      <OnboardingSheet open={showOnboarding} onComplete={completeOnboarding} />

      <FilterSheet
        open={filterSheet}
        onClose={() => setFilterSheet(false)}
        todayOnly={todayOnly}
        onTodayOnly={setTodayOnly}
        hideRead={hideRead}
        onHideRead={setHideRead}
        showSavedOnly={showSavedOnly}
        onShowSavedOnly={setShowSavedOnly}
        savedCount={savedIds.size}
        topTags={topTags}
        selectedTags={selectedTags}
        onClearTags={clearTags}
        onToggleTag={toggleTag}
        onMoreSettings={() => {
          setFilterSheet(false);
          setPrefsOpen(true);
        }}
      />

      {/* Detail panel */}
      {detailArticle && (
        <LazyDetailPanel
          article={detailArticle}
          clusterMembers={clusterMembers}
          whyRanked={whyRanked}
          onClose={closeDetail}
          isSaved={savedIds.has(detailArticle.id)}
          isRead={readIds.has(detailArticle.id)}
          onToggleSave={toggleSaveTracked}
          onToggleRead={toggleReadTracked}
          onMute={muteArticle}
          onMuteSource={muteSource}
          personal={personal}
        />
      )}

      {/* Preferences */}
      {prefsOpen && (
        <LazyPrefsPanel
          open={prefsOpen}
          onClose={() => setPrefsOpen(false)}
          prefs={prefs}
          onUpdate={updatePrefs}
          onReplacePrefs={replacePrefs}
          personal={personal}
        />
      )}

      {/* Stats panel */}
      {statsOpen && (
        <LazyStatsPanel
          open={statsOpen}
          articles={historicalArticles}
          readIds={readIds}
          savedIds={savedIds}
          prefs={prefs}
          onClose={() => setStatsOpen(false)}
        />
      )}

      {/* Batch action bar */}
      {batchMode && selectedIds.size > 0 && (
        <BatchBar
          count={selectedIds.size}
          onMarkRead={batchMarkRead}
          onSave={batchSave}
          onMute={batchMute}
          onCancel={exitBatch}
        />
      )}

      {/* Undo toast. The live region announcing it is a separate, always-
          mounted element below (not inside <Toast>, which remounts fresh
          — new key — on every toast): a screen reader region that appears
          in the DOM with its content already inside it, at the same
          instant, is unreliably announced by many screen reader/browser
          combinations. A persistent empty region that has its text
          updated afterward is the pattern that actually works. */}
      {toast && (
        <Toast
          key={toast.key}
          message={toast.message}
          onUndo={toast.undo}
          onDismiss={dismissToast}
        />
      )}
      <div aria-live="polite" role="status" className="sr-only">
        {toast?.message ?? ""}
      </div>

      {/* Mobile bottom navigation */}
      <BottomNav
        todayOnly={todayOnly}
        showSavedOnly={showSavedOnly}
        savedCount={savedIds.size}
        filterCount={[hideRead, selectedTags.size > 0].filter(Boolean).length}
        todayUnreadCount={todayUnreadCount}
        readProgress={readProgress}
        onTodayToggle={() => setTodayOnly((v) => !v)}
        onSearchFocus={() => searchMRef.current?.focus()}
        onSavedToggle={() => setShowSavedOnly((v) => !v)}
        onFilterSheet={() => setFilterSheet(true)}
      />
    </div>
  );
}
