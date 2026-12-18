import { Link } from 'react-router-dom';
import { FunRatingCard, HostFunRatingsCard } from '../components/FunRatingCard';
import { SendThankYouCard } from '../components/ThankYouCard';
import { useExchangeOutlet } from './ExchangeLayout';

export function ExchangeWrapUpPage() {
  const {
    exchange,
    isDrawn,
    isOrganizer,
    myParticipant,
    sentThankYou,
    sendThankYouNote,
    myFunRating,
    submitFunRatingNote,
    getAccessToken,
  } = useExchangeOutlet();

  if (!isDrawn) {
    return (
      <section className="rounded-lg border border-hairline bg-surface p-7 space-y-3 sm:p-10">
        <h2 className="font-display text-2xl font-semibold text-ink">
          Wrap-up opens after names are drawn
        </h2>
        <p className="max-w-md text-sm text-ink-muted">
          Once the host draws names, you can send a private thank-you note to your Anonymous Gifter here.
        </p>
        <div className="pt-1">
          <Link
            to={`/exchanges/${exchange.id}`}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-pine underline-offset-4 hover:underline"
          >
            &larr; Back to Overview
          </Link>
        </div>
      </section>
    );
  }

  const showFunRatings = Boolean(exchange.enable_fun_ratings);

  if (!myParticipant && !(showFunRatings && isOrganizer)) {
    return (
      <section className="rounded-lg border border-hairline bg-surface p-6 space-y-3">
        <h2 className="font-display text-xl font-semibold text-ink">Wrap-up</h2>
        <p className="text-sm text-ink-muted">
          You organized this exchange without joining as a participant, so thank-you notes are for joined participants.
        </p>
        <div>
          <Link
            to={`/exchanges/${exchange.id}`}
            className="inline-flex items-center gap-1.5 text-xs font-medium text-pine underline-offset-4 hover:underline"
          >
            &larr; Back to Overview
          </Link>
        </div>
      </section>
    );
  }

  return (
    <div className="divide-y divide-hairline rounded-xl border border-hairline bg-surface">
      {myParticipant && (
        <SendThankYouCard
          displayName={myParticipant.display_name}
          sentThankYou={sentThankYou}
          onSend={sendThankYouNote}
        />
      )}

      {showFunRatings && myParticipant && (
        <FunRatingCard myFunRating={myFunRating} onSubmit={submitFunRatingNote} />
      )}

      {showFunRatings && isOrganizer && (
        <HostFunRatingsCard
          exchangeId={exchange.id}
          exchangeTitle={exchange.title}
          getAccessToken={getAccessToken}
          refreshTrigger={myFunRating?.id ?? null}
        />
      )}
    </div>
  );
}
