import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  Link,
  NavLink,
  Outlet,
  useLocation,
  useNavigate,
  useOutletContext,
  useParams,
} from 'react-router-dom';
import { AddToCalendarMenu } from '../components/AddToCalendarMenu';
import {
  CalendarIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  SpinnerIcon,
  UsersIcon,
} from '../components/Icons';
import { ExchangePageSkeleton, useDebugLoadingPreview } from '../components/LoadingPlaceholders';
import { useAuth } from '../hooks/useAuth';
import { useExchange, type LiveConnectionStatus, type WishlistUpdateInput } from '../hooks/useExchange';
import { warmUpBackend } from '../lib/api';
import { formatBudget, formatExchangeDate } from '../lib/validation';
import type {
  AnonymousMessage,
  AnonymousSenderRole,
  Assignment,
  Exchange,
  Exclusion,
  FunRating,
  Participant,
  ReceiptStatus,
  ThankYouNote,
  ThankYouReaction,
  UserProfile,
} from '../types/database';

export interface ExchangeOutletContext {
  exchange: Exchange;
  participants: Participant[];
  exclusions: Exclusion[];
  myParticipant: Participant | null;
  myAssignment: Assignment | null;
  recipient: Participant | null;
  outgoingMessages: AnonymousMessage[];
  incomingMessages: AnonymousMessage[];
  incomingAssignmentId: string | null;
  receivedThankYou: ThankYouNote | null;
  sentThankYou: ThankYouNote | null;
  myFunRating: FunRating | null;
  refreshing: boolean;
  liveStatus: LiveConnectionStatus;
  user: UserProfile;
  isOrganizer: boolean;
  isDrawn: boolean;
  targetCount: number | null;
  isFull: boolean;
  spotsRemaining: number;
  canDraw: boolean;
  inviteUrl: string;
  getAccessToken: (forceRefresh?: boolean) => Promise<string | null>;
  reload: () => Promise<void>;
  updateMyWishlist: (input: WishlistUpdateInput) => Promise<void>;
  updateTargetParticipants: (target: number | null) => Promise<void>;
  addExclusion: (
    giverParticipantId: string,
    excludedParticipantId: string,
    mutual: boolean,
  ) => Promise<void>;
  removeExclusion: (exclusionId: string) => Promise<void>;
  unsealAssignment: () => Promise<void>;
  sendAnonymousMessage: (
    assignmentId: string,
    senderRole: AnonymousSenderRole,
    body: string,
  ) => Promise<void>;
  sendThankYouNote: (reaction: ThankYouReaction, note: string) => Promise<void>;
  receipt: ReceiptStatus | null;
  confirmReceived: () => Promise<void>;
  submitFunRatingNote: (
    stars: number | null,
    banter: string,
    voteCompile: boolean | null,
  ) => Promise<void>;
}

export function useExchangeOutlet(): ExchangeOutletContext {
  return useOutletContext<ExchangeOutletContext>();
}

export function ExchangeLayout() {
  const { id } = useParams<{ id: string }>();
  const { user, loading: authLoading, getAccessToken } = useAuth();
  const debugPreviewLoading = useDebugLoadingPreview();
  const navigate = useNavigate();
  const location = useLocation();
  const [mobileDetailsOpen, setMobileDetailsOpen] = useState(false);
  const navRef = useRef<HTMLElement>(null);
  const [indicator, setIndicator] = useState({ left: 0, width: 0, ready: false, animate: false });

  const {
    exchange,
    participants,
    exclusions,
    myParticipant,
    myAssignment,
    recipient,
    outgoingMessages,
    incomingMessages,
    incomingAssignmentId,
    receivedThankYou,
    sentThankYou,
    myFunRating,
    loading,
    refreshing,
    error,
    liveStatus,
    reload,
    updateMyWishlist,
    updateTargetParticipants,
    addExclusion,
    removeExclusion,
    unsealAssignment,
    sendAnonymousMessage,
    sendThankYouNote,
    submitFunRatingNote,
    receipt,
    confirmReceived,
  } = useExchange(id);

  useEffect(() => {
    if (!authLoading && !user && id) {
      navigate(`/auth?redirect=${encodeURIComponent(location.pathname)}`, { replace: true });
    }
  }, [authLoading, id, location.pathname, navigate, user]);

  useEffect(() => {
    if (!authLoading && user) {
      warmUpBackend();
    }
  }, [authLoading, user]);

  const tabsVisible = !(loading || authLoading || debugPreviewLoading) && Boolean(exchange && user);
  const revealedAt = myAssignment?.revealed_at ?? null;
  const incomingCount = incomingMessages.length;

  // Slide the tab indicator to the active tab; first measurement snaps, later ones animate.
  useLayoutEffect(() => {
    if (!tabsVisible) return;
    const nav = navRef.current;
    if (!nav) return;
    const measure = () => {
      const active = nav.querySelector<HTMLElement>('a[aria-current="page"]');
      if (!active) {
        setIndicator((prev) => ({ ...prev, ready: false }));
        return;
      }
      setIndicator((prev) => ({
        left: active.offsetLeft,
        width: active.offsetWidth,
        ready: true,
        animate: prev.ready,
      }));
    };
    measure();
    window.addEventListener('resize', measure);
    return () => window.removeEventListener('resize', measure);
  }, [tabsVisible, location.pathname, exchange?.status, revealedAt, incomingCount, liveStatus]);

  const isOrganizer = Boolean(exchange && user && exchange.organizer_id === user.id);
  const isDrawn = exchange?.status === 'drawn' || exchange?.status === 'completed';
  const targetCount =
    exchange &&
    typeof exchange.target_participants === 'number' &&
    !Number.isNaN(exchange.target_participants)
      ? exchange.target_participants
      : null;
  const isFull = targetCount !== null && participants.length >= targetCount;
  const spotsRemaining = targetCount !== null ? Math.max(0, targetCount - participants.length) : 0;
  const canDraw = targetCount !== null ? participants.length === targetCount : participants.length >= 3;
  const inviteUrl = exchange ? `${window.location.origin}/join/${exchange.invite_code}` : '';
  const exchangeUrl = exchange ? `${window.location.origin}/exchanges/${exchange.id}` : '';

  const outletContext = useMemo<ExchangeOutletContext | null>(() => {
    if (!exchange || !user) return null;
    return {
      exchange,
      participants,
      exclusions,
      myParticipant,
      myAssignment,
      recipient,
      outgoingMessages,
      incomingMessages,
      incomingAssignmentId,
      receivedThankYou,
      sentThankYou,
      myFunRating,
      refreshing,
      liveStatus,
      user,
      isOrganizer,
      isDrawn,
      targetCount,
      isFull,
      spotsRemaining,
      canDraw,
      inviteUrl,
      getAccessToken,
      reload,
      updateMyWishlist,
      updateTargetParticipants,
      addExclusion,
      removeExclusion,
      unsealAssignment,
      sendAnonymousMessage,
      sendThankYouNote,
      submitFunRatingNote,
      receipt,
      confirmReceived,
    };
  }, [
    addExclusion,
    confirmReceived,
    receipt,
    canDraw,
    exchange,
    exclusions,
    getAccessToken,
    incomingAssignmentId,
    incomingMessages,
    inviteUrl,
    isDrawn,
    isFull,
    isOrganizer,
    liveStatus,
    myAssignment,
    myFunRating,
    myParticipant,
    outgoingMessages,
    participants,
    receivedThankYou,
    recipient,
    refreshing,
    reload,
    removeExclusion,
    sendAnonymousMessage,
    sendThankYouNote,
    sentThankYou,
    spotsRemaining,
    submitFunRatingNote,
    targetCount,
    unsealAssignment,
    updateMyWishlist,
    updateTargetParticipants,
    user,
  ]);

  if (loading || authLoading || debugPreviewLoading) {
    return <ExchangePageSkeleton />;
  }

  if (error || !exchange || !user || !outletContext) {
    return (
      <div className="mx-auto max-w-xl space-y-4 rounded-xl border border-hairline bg-surface p-7">
        <h1 className="font-display text-2xl font-semibold text-ink">Unable to open exchange</h1>
        <p className="text-sm text-ink-muted">
          {error ?? 'You do not have permission to view this exchange.'}
        </p>
        <Link
          to="/"
          className="inline-flex items-center rounded-md border border-hairline bg-surface-subtle px-4 py-2 text-sm font-medium text-ink hover:bg-hairline/60"
        >
          Back home
        </Link>
      </div>
    );
  }

  const tabClass = ({ isActive }: { isActive: boolean }) =>
    `relative z-10 inline-flex min-h-[38px] shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-[13px] transition-colors duration-200 whitespace-nowrap sm:gap-2 sm:px-4 sm:text-sm ${
      isActive ? 'font-semibold text-ink' : 'text-ink-muted hover:text-ink'
    }`;

  return (
    <div className="animate-fade-in space-y-6">
      <div>
        <Link
          to="/"
          className="inline-flex items-center gap-1.5 rounded-full border border-hairline bg-surface px-3 py-1 text-xs font-medium text-ink-muted transition-colors hover:bg-surface-subtle hover:text-ink"
        >
          &larr; All exchanges
        </Link>
      </div>

      <header className="relative rounded-2xl border border-hairline bg-surface p-4 sm:p-6 space-y-3 sm:space-y-4">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 overflow-hidden rounded-2xl"
        >
          <div className={`h-1 w-full ${isDrawn ? 'bg-seal' : 'bg-pine'}`} />
        </div>
        {refreshing && (
          <div
            aria-hidden="true"
            className="h-0.5 w-full overflow-hidden rounded-full bg-surface-subtle"
          >
            <div className="animate-progress-bar h-full rounded-full bg-pine/75" />
          </div>
        )}
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1.5">
            <h1 className="font-display text-3xl font-semibold text-ink sm:text-4xl">
              {exchange.title}
            </h1>
            {exchange.description && (
              <p className="max-w-[65ch] text-sm leading-relaxed text-ink-muted">
                {exchange.description}
              </p>
            )}
          </div>
          <div className="flex items-center gap-2">
            {refreshing && (
              <span
                role="status"
                aria-live="polite"
                className="inline-flex items-center gap-1.5 text-xs text-ink-muted"
              >
                <SpinnerIcon className="h-3 w-3" aria-hidden="true" />
                Syncing...
              </span>
            )}
            <span
              className={`rounded-full px-3 py-1 text-xs font-medium ${
                isDrawn ? 'bg-seal/10 text-seal' : 'bg-pine/10 text-pine'
              }`}
            >
              {isDrawn ? 'Names drawn' : 'Open'}
            </span>
          </div>
        </div>

        <div className="border-t border-hairline pt-3 sm:pt-4">
          <button
            type="button"
            aria-expanded={mobileDetailsOpen}
            aria-controls="exchange-header-details"
            onClick={() => setMobileDetailsOpen((prev) => !prev)}
            className="flex w-full items-center justify-between gap-2 text-left text-xs text-ink-muted sm:hidden"
          >
            <span className="flex min-w-0 items-center gap-2 truncate">
              <CalendarIcon className="h-3.5 w-3.5 shrink-0 text-pine" aria-hidden="true" />
              <span className="truncate font-medium text-ink">
                {formatExchangeDate(exchange.exchange_date)}
              </span>
              <span aria-hidden="true">&middot;</span>
              <span className="inline-flex shrink-0 items-center gap-1">
                <UsersIcon className="h-3.5 w-3.5 text-pine" aria-hidden="true" />
                <span>
                  {targetCount !== null
                    ? `${participants.length}/${targetCount}`
                    : participants.length}
                </span>
              </span>
            </span>
            <span className="inline-flex shrink-0 items-center gap-1 font-medium text-pine">
              {mobileDetailsOpen ? 'Hide' : 'Details'}
              {mobileDetailsOpen ? (
                <ChevronUpIcon className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ChevronDownIcon className="h-3.5 w-3.5" aria-hidden="true" />
              )}
            </span>
          </button>

          <div
            id="exchange-header-details"
            className={`${mobileDetailsOpen ? 'mt-2.5 grid' : 'hidden'} gap-2.5 text-xs text-ink-muted sm:mt-0 sm:grid sm:grid-cols-3`}
          >
            <div className="flex flex-wrap items-center gap-2 rounded-lg bg-surface-subtle/60 px-3 py-2">
              <span className="inline-flex items-center gap-1.5 font-medium text-ink">
                <CalendarIcon className="h-3.5 w-3.5 text-pine" aria-hidden="true" />
                {formatExchangeDate(exchange.exchange_date)}
              </span>
              {exchange.exchange_date && (
                <AddToCalendarMenu
                  event={{
                    id: exchange.id,
                    title: exchange.title,
                    exchangeDate: exchange.exchange_date,
                    description: exchange.description,
                    budgetAmount: exchange.budget_amount,
                    currency: exchange.currency,
                    exchangeUrl,
                  }}
                />
              )}
            </div>
            <div className="flex items-center gap-1.5 rounded-lg bg-surface-subtle/60 px-3 py-2">
              <span>Budget:</span>
              <strong className="font-medium text-ink">
                {formatBudget(exchange.budget_amount, exchange.currency)}
              </strong>
            </div>
            <div className="flex items-center gap-1.5 rounded-lg bg-surface-subtle/60 px-3 py-2">
              <UsersIcon className="h-3.5 w-3.5 text-pine" aria-hidden="true" />
              <span className="font-medium text-ink">
                {targetCount !== null
                  ? `${participants.length} of ${targetCount} participants`
                  : `${participants.length} ${participants.length === 1 ? 'participant' : 'participants'}`}
              </span>
            </div>
          </div>
        </div>
      </header>

      <div>
        <nav
          ref={navRef}
          aria-label="Exchange sections"
          className="relative inline-flex max-w-full items-center gap-1 overflow-x-auto rounded-xl border border-hairline bg-surface-subtle/80 p-1"
        >
          <span
            aria-hidden="true"
            style={{
              width: indicator.width,
              transform: `translateX(${indicator.left}px)`,
              opacity: indicator.ready ? 1 : 0,
              transition: indicator.animate
                ? 'transform 380ms cubic-bezier(0.16, 1, 0.3, 1), width 380ms cubic-bezier(0.16, 1, 0.3, 1)'
                : 'none',
            }}
            className="pointer-events-none absolute bottom-1 left-0 top-1 rounded-lg border border-hairline bg-surface shadow-sm"
          />
          <NavLink to={`/exchanges/${exchange.id}`} end className={tabClass}>
            <span>Overview</span>
          </NavLink>

          <NavLink to={`/exchanges/${exchange.id}/match`} className={tabClass}>
            <span>Secret Match</span>
            {isDrawn && myAssignment && !myAssignment.revealed_at && (
              <span className="rounded-full bg-seal/10 px-1.5 py-0.5 text-[11px] font-semibold leading-none text-seal sm:px-2 sm:text-[10px]">
                Sealed
              </span>
            )}
          </NavLink>

          <NavLink to={`/exchanges/${exchange.id}/qa`} className={tabClass}>
            <span>
              <span className="sr-only sm:not-sr-only">Anonymous </span>Q&amp;A
            </span>
            {isDrawn && liveStatus === 'live' && (
              <span
                className="relative flex h-2 w-2"
                aria-label="Live connected"
                title="Live connected"
              >
                <span
                  className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75"
                  aria-hidden="true"
                />
                <span
                  className="relative inline-flex h-2 w-2 rounded-full bg-emerald-500"
                  aria-hidden="true"
                />
              </span>
            )}
            {isDrawn && incomingMessages.length > 0 && (
              <span className="rounded-full bg-pine/10 px-1.5 py-0.5 text-[11px] font-semibold leading-none text-pine sm:px-2 sm:text-[10px]">
                {incomingMessages.length}
              </span>
            )}
          </NavLink>

          {isDrawn && (
            <NavLink to={`/exchanges/${exchange.id}/wrap-up`} className={tabClass}>
              <span>Wrap-up</span>
            </NavLink>
          )}
        </nav>
      </div>

      <div key={location.pathname} className="animate-fade-in">
        <Outlet context={outletContext} />
      </div>
    </div>
  );
}
