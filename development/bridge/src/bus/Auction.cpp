#include "Auction.h"
#include "core/Loc.h"
#include "core/Log.h"

#include "TopicRouter.h"
#include "SubscriptionRegistry.h"
#include "UtteranceStore.h"
#include "market/MarketRegistry.h"
#include "Hold.h"
#include "core/Events.h"
#include "core/MainThread.h"
#include "core/Scheduler.h"
#include "core/Settings.h"

#include <spdlog/spdlog.h>

#include <algorithm>
#include <chrono>
#include <utility>
#include <vector>

namespace SpeechBroker
{
	Auction::Result Auction::Share(const std::vector<BidRecord>& a_survivors,
		const BidRecord& a_top) const
	{
		Result result;

		const char* stranger = a_top.phrase.empty()
		                           ? Loc::Get("$SPEECHBROKER_REASON_WINNER_UNKNOWN_COMMAND")
		                           : Loc::Get("$SPEECHBROKER_REASON_OTHER_COMMAND");

		for (const auto& bid : a_survivors) {
			const bool same = bid.ns == a_top.ns ||
			                  (!a_top.phrase.empty() && bid.phrase == a_top.phrase);
			if (!same) {
				result.denied[bid.ns] = stranger;
			} else if (bid.greedy) {
				result.denied[bid.ns] = Loc::Get("$SPEECHBROKER_REASON_LOST_AND_GREEDY");
			} else {
				result.winners.push_back(bid.ns);
			}
		}
		return result;
	}

	Auction::Result Auction::Exclusive(const std::string& a_ns, const std::string& a_reason,
		const std::vector<BidRecord>& a_scope) const
	{
		Result result;
		result.winners.push_back(a_ns);
		result.reason = a_reason;
		for (const auto& bid : a_scope) {
			if (bid.ns != a_ns) {
				result.denied[bid.ns] = a_reason;
			}
		}
		return result;
	}

	std::vector<BidRecord> Auction::Survivors(Result& a_result) const
	{
		std::vector<BidRecord> survivors;
		const auto heard = SubscriptionRegistry::ForVocabulary(_utterance);
		for (const auto& bid : _utterance.bids) {
			const auto declared = Text::Normalize(bid.phrase);
			if (!bid.phrase.empty() && (heard.text.empty() || declared.negations != heard.negations ||
				    Text::AmbiguousNe(heard, declared, bid.pairedNe))) {
				// A refinement may have added, removed or moved a negation
				// since the bid. A manual bid has no phrase to recheck.
				a_result.denied[bid.ns] = Loc::Get("$SPEECHBROKER_REASON_OTHER_COMMAND");
			} else if (bid.confidence >= Settings::Get().MinConfidence(bid.costClass)) {
				survivors.push_back(bid);
			} else {
				a_result.denied[bid.ns] = Loc::Get("$SPEECHBROKER_REASON_BELOW_THRESHOLD");
			}
		}
		return survivors;
	}

	std::vector<BidRecord> Auction::Tied(const std::vector<BidRecord>& a_survivors, float a_need) const
	{
		std::vector<BidRecord> tied;
		for (const auto& bid : a_survivors) {
			if (a_survivors.front().confidence - bid.confidence < a_need) {
				tied.push_back(bid);
			}
		}
		return tied;
	}

	bool Auction::SameCommand(const std::vector<BidRecord>& a_tied) const
	{
		if (a_tied.front().phrase.empty()) {
			return false;
		}
		for (const auto& bid : a_tied) {
			if (bid.phrase != a_tied.front().phrase) {
				return false;
			}
		}
		return true;
	}

	Auction::Result Auction::BreakTie(const std::vector<BidRecord>& a_survivors, float a_need) const
	{
		Result     result;
		const auto tied = Tied(a_survivors, a_need);

		// The order from the settings is a direct instruction from the player, and it
		// outranks any reasoning of ours: if they named who is in charge here, there
		// is nothing to argue about.
		auto             best = Settings::kNoPriority;
		std::size_t      count = 0;
		const BidRecord* chosen = nullptr;
		for (const auto& bid : tied) {
			const auto place = Settings::Get().PriorityIndex(bid.ns);
			if (place < best) {
				best = place;
				count = 1;
				chosen = &bid;
			} else if (place == best) {
				++count;
			}
		}
		if (best != Settings::kNoPriority && count == 1) {
			return Exclusive(chosen->ns, Loc::Get("$SPEECHBROKER_REASON_PRIORITY"),
				a_survivors);
		}

		// The order says nothing. What happens next depends on whether the argument is
		// about one thing. Different commands at indistinguishable confidence mean an
		// ambiguous utterance: it can be understood two ways and both readings are
		// equally plausible. Doing anything at all about it amounts to guessing.
		if (!SameCommand(tied)) {
			result.reason = Loc::Get("$SPEECHBROKER_REASON_AMBIGUOUS");
			for (const auto& bid : a_survivors) {
				result.denied[bid.ns] = result.reason;
			}
			return result;
		}

		// There is no ambiguity: everybody recognised one and the same command, and
		// the argument is not about what was said but about whose command it is.
		// Confidence will never settle that, so it is settled by the declared
		// willingness to share. A greedy bidder loses nothing by this: it declared
		// "mine alone or not at all" itself and drops out by its own condition when
		// somebody else wins.
		if (Settings::Get().sharedWinsTie) {
			// The arguers were already checked for one command above, but the sharing
			// runs over all the survivors: one left behind by a whole margin may also
			// recognise the same phrase, and there is nothing to refuse it for. One that
			// recognised something else gets no prize even if it passed the threshold.
			auto shared = Share(a_survivors, tied.front());
			if (!shared.winners.empty()) {
				shared.reason = Loc::Get("$SPEECHBROKER_REASON_SHARED_TAKES_TIE");
				return shared;
			}
		}

		result.reason = Loc::Get("$SPEECHBROKER_REASON_ALL_GREEDY");
		for (const auto& bid : a_survivors) {
			result.denied[bid.ns] = result.reason;
		}
		return result;
	}

	Auction::Result Auction::Decide() const
	{
		Result result;

		// No bids at all and bids that failed are different things, and boiling them
		// down to one line in the log means lying in the diagnosis: in the run of
		// 04.09 that line was given to 34 utterances out of 36, and not one of them
		// had any bids.
		if (_utterance.bids.empty()) {
			result.reason = Loc::Get("$SPEECHBROKER_REASON_NO_BIDS");
			return result;
		}

		auto survivors = Survivors(result);

		if (survivors.empty()) {
			result.reason = Loc::Get("$SPEECHBROKER_REASON_NO_BID_PASSED");
			return result;
		}

		// THE MODEL'S SCORE IS ITS OPINION OF ITS OWN TRANSCRIPTION, AND IT ANSWERS A
		// DIFFERENT QUESTION FROM A BID. The score says how comfortable the model is
		// that these are the words that were spoken; the bid says how sure a
		// subscriber is that those words are its phrase. Multiplying one into the
		// other is not what this used to do - it used the score as a veto over the
		// whole auction, ahead of everything, and on 22.09.2026 that veto threw away
		// four commands heard verbatim, each one recognised by both subscribers at a
		// confidence of 1.00: "проверка связи" at 0.04, "что вокруг" at 0.11 and 0.20.
		// In the same run a sentence nobody wanted and nobody bid on scored 0.97. The
		// number was refusing precisely the utterances this whole thing exists to act
		// upon.
		//
		// So it stops being a veto over recognition and keeps the one job it can
		// honestly do: holding back what is EXPENSIVE TO GET WRONG. A reversible
		// action costs a second to undo and the player can simply repeat themselves,
		// so a subscriber that cleared its own confidence bar is believed. A costly
		// one cannot be taken back, and there the model's doubt still counts - asking
		// again is cheaper than a mistake. The axis is the cost class, which is where
		// the player's tolerance for risk is already expressed (Settings::MinConfidence,
		// MinMargin), rather than a new number invented to fit six measurements.
		//
		// What guards against a model inventing words over silence is not this either:
		// it is the ears refusing to send a buffer that never reached the peak, which
		// is a measurement of the sound rather than an opinion about it.
		if (_utterance.score < Settings::Get().minUtteranceScore) {
			const auto weak = Loc::Get("$SPEECHBROKER_REASON_UTTERANCE_TOO_WEAK");
			std::vector<BidRecord> believed;
			for (const auto& bid : survivors) {
				if (Settings::IsCostly(bid.costClass)) {
					result.denied[bid.ns] = weak;
				} else {
					believed.push_back(bid);
				}
			}
			if (believed.size() != survivors.size()) {
				Log::Info("$SPEECHBROKER_LOG_WEAK_UTTERANCE_HELD_BACK", _utterance.id,
					_utterance.score, Settings::Get().minUtteranceScore,
					survivors.size() - believed.size(), believed.size());
			}
			survivors = std::move(believed);
			if (survivors.empty()) {
				result.reason = weak;
				return result;
			}
		}


		std::sort(survivors.begin(), survivors.end(), [](const BidRecord& a, const BidRecord& b) {
			if (a.confidence != b.confidence) {
				return a.confidence > b.confidence;
			}
			const auto pa = Settings::Get().PriorityIndex(a.ns);
			const auto pb = Settings::Get().PriorityIndex(b.ns);
			return pa != pb ? pa < pb : a.ns < b.ns;
		});

		const auto top = survivors.front();

		// From here only the survivors argue, and the verdict concerns only them.
		Result verdict;
		const auto need = Settings::Get().MinMargin(top.costClass);
		if (survivors.size() > 1 && top.confidence - survivors[1].confidence < need) {
			verdict = BreakTie(survivors, need);
		} else if (top.greedy) {
			verdict = Exclusive(top.ns, Loc::Get("$SPEECHBROKER_REASON_GREEDY_WON"), survivors);
		} else {
			verdict = Share(survivors, top);
			verdict.reason = verdict.winners.size() > 1
			                     ? Loc::Get("$SPEECHBROKER_REASON_SHARED_WON")
			                     : Loc::Get("$SPEECHBROKER_REASON_SHARED_ALONE");
		}

		// Those who dropped out on the threshold were never in the circle of the
		// argument and are not in the verdict: their reason was written down earlier
		// and is simply added. That makes the merge one for every outcome; there
		// used to be two of them with different meanings, and in the branch of the
		// order somebody who dropped out on the threshold got the wrong reason.
		verdict.denied.insert(result.denied.begin(), result.denied.end());
		return verdict;
	}

	Auctioneer& Auctioneer::Get()
	{
		static Auctioneer instance;
		return instance;
	}

	void Auctioneer::Receive(std::int32_t a_id)
	{
		auto stored = UtteranceStore::Get().Find(a_id);
		if (!stored) {
			return;
		}

		// The topic is chosen BEFORE the decision to hold: the room depends on it,
		// and what is said in combat is heard by different people than what is said
		// out in the world.
		//
		// And it is chosen once. The topic belongs to the moment the phrase was said,
		// not to the moment it is announced: a held utterance is let go seconds
		// later, by which time the combat may have ended or a menu opened. Offer
		// used to choose the topic afresh, and in the live run of 07.09 a fireball
		// said in combat and held by the combat room went out as an
		// SpeechBroker_Speech_World event - holding counted the risk by one room while the
		// announcement went to another.
		auto item = *stored;
		item.topic = TopicRouter::Pick(item);
		UtteranceStore::Get().UpdateRouting(item);

		const auto verdict = Hold::Judge(item);
		if (!verdict.hold) {
			if (verdict.audience > 0) {
				Log::Info("$SPEECHBROKER_LOG_HANDED_AT_ONCE", a_id, verdict.reason);
			}
			Offer(a_id);
			return;
		}

		item.held = true;
		item.holdReason = verdict.reason;
		UtteranceStore::Get().UpdateRouting(item);
		Log::Info("$SPEECHBROKER_LOG_HELD", a_id, verdict.reason);

		// The ceiling is not the main path but insurance. Usually the hold ends
		// earlier: either the continuation arrives and the fragment is thrown away
		// altogether, or the person falls silent and the engine sends a finished
		// utterance itself.
		if (verdict.ceilingMs > 0) {
			Scheduler::Get().After(std::chrono::milliseconds(verdict.ceilingMs), [a_id]() {
				MainThread::Post([a_id]() {
					Auctioneer::Get().Release(a_id, Loc::Get("$SPEECHBROKER_REASON_CEILING"));
				});
			});
		}
	}

	void Auctioneer::Release(std::int32_t a_id, const std::string& a_why)
	{
		auto stored = UtteranceStore::Get().Find(a_id);
		if (!stored || !stored->held) {
			return;
		}
		if (stored->supersededBy != 0) {
			// The continuation got here in time: the fragment is no longer played out.
			return;
		}

		auto item = *stored;
		item.held = false;
		UtteranceStore::Get().UpdateRouting(item);
		Log::Info("$SPEECHBROKER_LOG_LET_GO", a_id, a_why);
		Offer(a_id);
	}

	void Auctioneer::Supersede(std::int32_t a_newId, const std::vector<std::int32_t>& a_older)
	{
		for (const auto older : a_older) {
			auto stored = UtteranceStore::Get().Find(older);
			if (!stored || stored->supersededBy != 0) {
				continue;
			}

			auto item = *stored;
			item.supersededBy = a_newId;
			const bool wasHeld = item.held;
			item.held = false;
			UtteranceStore::Get().UpdateRouting(item);

			if (wasHeld) {
				// Held, and rightly so: the phrase went on and the fragment never went
				// anywhere. This is the case the whole thing was built for.
				Log::Info("$SPEECHBROKER_LOG_DROPPED",
					older, a_newId);
				continue;
			}

			if (!item.winners.empty()) {
				// Handed over in time. The bridge cannot undo what was done - it does not
				// know what exactly the subscriber did - but it is obliged to say so. Only
				// the winner itself knows how to put things right.
				std::string who;
				for (const auto& winner : item.winners) {
					who += who.empty() ? winner : ", " + winner;
				}
				Log::Warn("$SPEECHBROKER_LOG_REVOKED",
					older, who, a_newId);
				Events::Send("SpeechBroker_Revoked", "", static_cast<float>(older));
			}
		}
	}

	void Auctioneer::Offer(std::int32_t a_id)
	{
		auto stored = UtteranceStore::Get().Find(a_id);
		if (!stored) {
			return;
		}

		// The topic was chosen when the utterance was taken in and is not revisited
		// here: see Receive.
		auto item = *stored;
		item.offeredAt = std::chrono::steady_clock::now();
		UtteranceStore::Get().UpdateRouting(item);

		// The tidying happens right here: nothing happens in the store more often
		// than an utterance does, and a sweeper thread of its own would also have to
		// be stopped on exit.
		UtteranceStore::Get().PruneIfDue(Settings::Get().utteranceTtlSec,
			Settings::Get().utteranceMaxStored);

		// Observers see every utterance whatever the topic - that is exactly how a mod
		// can show that something did not reach it, and why.
		// An event is a doorbell: there is only the number of the utterance in it.
		// The subscriber learns the topic from the name of the event, and for
		// SpeechBroker_Speech_Any by calling GetTopic. The text is always taken from the
		// bridge: the accurate model may refine it after the broadcast, and a copy
		// inside the event would part company with the truth.
		Events::Send("SpeechBroker_Speech_Any", "", static_cast<float>(a_id));
		Events::Send(TopicRouter::EventName(item.topic), "", static_cast<float>(a_id));

		// The installed markets are offered the same packet at the same moment. This
		// is not the auction telling them: the auction is itself on its way to being
		// one of them, and until that move the two paths run side by side - the
		// built-in one through the events above, an installed market through its own
		// callback. Neither can see the other, which is the property the contract
		// promises. A correction may already have arrived while notifying
		// subscribers. Take one current snapshot for the whole market round.
		if (auto current = UtteranceStore::Get().Find(a_id)) {
			MarketRegistry::Get().Offer(*current);
		}
		// The readings of the world, once per announced utterance. Nothing else in
		// the game can show them: a subscriber has to ask for them by key, and a
		// build whose subscribers were written before the channel existed asks for
		// nothing. Without this line a game run could not tell "the collectors read
		// nothing" from "the packet never carried it".
		if (!item.state.empty()) {
			std::string readings;
			for (const auto& entry : item.state) {
				if (!readings.empty()) {
					readings += ", ";
				}
				readings += entry.first + "=" + entry.second;
			}
			Log::Info("$SPEECHBROKER_LOG_WORLD_READ", a_id, readings);
		}

		Scheduler::Get().After(std::chrono::milliseconds(Settings::Get().bidWindowMs), [a_id]() {
			MainThread::Post([a_id]() { Auctioneer::Get().Settle(a_id); });
		});
	}

	void Auctioneer::Settle(std::int32_t a_id)
	{
		auto stored = UtteranceStore::Get().Find(a_id);
		if (!stored || stored->awarded) {
			return;
		}

		const auto result = Auction{ *stored }.Decide();

		std::string outcome;
		for (const auto& winner : result.winners) {
			outcome += outcome.empty() ? winner : ", " + winner;
		}
		if (outcome.empty()) {
			outcome = Loc::Get("$SPEECHBROKER_WORD_NOBODY");
		}

		if (!UtteranceStore::Get().SetOutcome(stored, result.winners, result.denied,
			    outcome + " - " + result.reason)) {
			// A late bid or a refinement won the race. Reconsider on the
			// main thread without blocking it or broadcasting a stale award.
			Scheduler::Get().After(std::chrono::milliseconds::zero(), [a_id]() {
				MainThread::Post([a_id]() { Auctioneer::Get().Settle(a_id); });
			});
			return;
		}

		// THE NUMBER THAT DECIDED IS PRINTED NEXT TO THE DECISION. The run of
		// 20.09.2026 reported eight utterances refused as "heard below the
		// threshold" and nobody, here or in the game, could say by how much: the
		// reason was a sentence and the score was nowhere. A threshold whose
		// measurements are invisible cannot be set by anyone, so both numbers go
		// out on every outcome, not only on a refusal.
		Log::Info("$SPEECHBROKER_LOG_SETTLED", a_id, stored->topic,
			stored->bids.size(), outcome, result.reason, stored->score,
			Settings::Get().minUtteranceScore);

		// One broadcast per outcome rather than per recipient: there is no name in the
		// event any more, and each participant asks IsWinner or GetDenyReason for
		// itself. The three names are kept not for their content - it is the same
		// for everybody - but for their condition: SpeechBroker_Award stays silent when
		// nobody won, SpeechBroker_Denied when nobody was refused, and SpeechBroker_Settled always
		// sounds.
		if (!result.winners.empty()) {
			Events::Send("SpeechBroker_Award", "", static_cast<float>(a_id));
		}
		if (!result.denied.empty()) {
			Events::Send("SpeechBroker_Denied", "", static_cast<float>(a_id));
		}
		Events::Send("SpeechBroker_Settled", "", static_cast<float>(a_id));
	}
}
