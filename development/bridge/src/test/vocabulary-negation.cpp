#include "bus/Auction.h"
#include "bus/SubscriptionRegistry.h"
#include "bus/Utterance.h"
#include "bus/UtteranceStore.h"
#include "core/Events.h"
#include "core/Scheduler.h"
#include "market/MarketRegistry.h"

#include <cstdio>
#include <initializer_list>
#include <string>
#include <utility>
#include <vector>

int main()
{
	auto& registry = SpeechBroker::SubscriptionRegistry::Get();
	const std::string ns = "Commands";
	registry.Subscribe(ns, { "world" });

	int failures = 0;
	const auto check = [&](const std::string& text, const std::string& phrase, float low,
		                   float high, std::initializer_list<SpeechBroker::Alternative> alternatives = {}) {
		SpeechBroker::Utterance item;
		item.topic = "world";
		item.text = text;
		item.alternatives = alternatives;
		const auto match = registry.Match(ns, item);
		const auto listeners = registry.Audience(item);
		const bool audience = phrase.empty() ? listeners.empty() :
			listeners.size() == 1 && listeners[0].ns == ns &&
			listeners[0].match.phrase == phrase && listeners[0].match.score == match.score;
		if (!audience || match.phrase != phrase || match.score < low || match.score > high ||
		    match.margin != match.score) {
			std::fprintf(stderr, "'%s' matched '%s' (%.3f, margin %.3f, audience %zu), expected '%s'\n",
				text.c_str(), match.phrase.c_str(), match.score, match.margin, listeners.size(), phrase.c_str());
			++failures;
		}
	};

	registry.SetVocabulary(ns, { "закрой дверь" });
	for (const auto* text : { "Не закрой дверь.", "Не закрывай дверь!", "не закрывает дверь.",
			 "НЕ,закрой дверь", "«НЕ»—закрой дверь", "Нет,закрой дверь", "нет закрой дверь",
			 "Ты не закрой дверь.", "Закрой дверь,не уходи", "Закрой дверь НЕ",
			 "не\u00a0закрой дверь", "не\u202fзакрой дверь", "не\u0301 закрой дверь" }) {
		check(text, "", 0.0f, 0.0f);
	}
	check("ЗАКРОЙ ДВЕРЬ!", "закрой дверь", 1.0f, 1.0f);
	check("Закрой двер.", "закрой дверь", 0.91f, 0.92f);
	for (const auto* text : { "Мне закрой дверь", "Небо закрой дверь", "Нету закрой дверь",
			 "Закрой дверь мне", "Недалеко закрой дверь" }) {
		check(text, "закрой дверь", 0.50f, 0.99f);
	}

	registry.SetVocabulary(ns, { "не закрывай дверь" });
	check("Закрывай дверь.", "", 0.0f, 0.0f);
	check("Нет, закрывай дверь.", "", 0.0f, 0.0f);
	check("Закрывай не дверь.", "", 0.0f, 0.0f);
	check("Не закрывай не дверь.", "", 0.0f, 0.0f);
	check("Не закрывай двер.", "не закрывай дверь", 0.93f, 0.95f);

	// Opposite commands must not reduce the winning margin.
	registry.SetVocabulary(ns, { "Закрывай дверь", "Не закрывай дверь" });
	check("не закрывай дверь.", "Не закрывай дверь", 1.0f, 1.0f);
	check("закрывай дверь!", "Закрывай дверь", 1.0f, 1.0f);
	// The top reading can drop or insert a negation. Preserve the alternatives
	// and do not let the first reading decide the command on its own.
	check("Закрывай дверь", "", 0.0f, 0.0f, { { "не закрывай дверь", 0.56f } });
	check("Не закрывай дверь", "", 0.0f, 0.0f, { { "закрывай дверь", 0.8f } });
	check("Закрывай дверь", "", 0.0f, 0.0f,
		{ { "Закрывай двер.", 0.8f }, { "Нет, закрывай дверь.", 0.3f } });
	check("Закрывай дверь", "Закрывай дверь", 1.0f, 1.0f, { { "Закрывай двер.", 0.8f } });
	check("Не закрывай дверь", "Не закрывай дверь", 1.0f, 1.0f,
		{ { "", 0.0f }, { "...", 0.05f }, { "НЕ закрывает дверь", 0.6f } });
	registry.SetVocabulary(ns, { "Дверьми не хлопай" });
	check("Дверьми НЕ хлопай!", "Дверьми не хлопай", 1.0f, 1.0f);
	check("Дверьми хлопай!", "", 0.0f, 0.0f);

	// Decoder outputs with a fused marker. The declared pair is ambiguous
	// even without a conflicting alternative. Never add a guessed word.
	registry.SetVocabulary(ns, { "Дверьми хлопай", "Дверьми не хлопай" });
	for (const auto* text : { "Дверь мини-хлопой.", "Двери мини-хлопой.", "Двери мини-хлопай.",
			 "дверьмени, хлопай", "Две ремени хвапой.", "Две ремени хвапы",
			 "Две\u202fремени хвапой!", "дверьмени хвапы" }) {
		check(text, "", 0.0f, 0.0f, { { "Дверьми не хлопай.", 0.2f } });
		check(text, "", 0.0f, 0.0f);
	}
	check("Дверьми не хвапать", "Дверьми не хлопай", 0.77f, 0.78f);
	check("Дверьми же хлопай", "Дверьми хлопай", 0.82f, 0.83f);
	check("Дверьми ну хлопай", "Дверьми хлопай", 0.82f, 0.83f);
	check("Дверь ми хлопай", "Дверьми хлопай", 0.93f, 0.94f);
	check("Дверьми хлопай же", "Дверьми хлопай", 0.82f, 0.83f);
	registry.SetVocabulary(ns, { "Рискуй", "Не рискуй" });
	check("Мирискуй.", "", 0.0f, 0.0f, { { "Не рискуй.", 0.2f } });
	check("Мирискуй.", "", 0.0f, 0.0f);
	check("Нерискуй.", "", 0.0f, 0.0f);
	check("Мир искуй", "", 0.0f, 0.0f);
	check("Ну рискуй", "Рискуй", 0.66f, 0.67f);
	check("Ты рискуй", "Рискуй", 0.66f, 0.67f);
	check("Рискуй!", "Рискуй", 1.0f, 1.0f);
	check("Не рискуй!", "Не рискуй", 1.0f, 1.0f);
	check("Рискую.", "Рискуй", 0.83f, 0.84f);
	registry.SetVocabulary(ns, { "Пока не иди за мной", "Пока иди за мной" });
	check("ПОКО НИДИ ЗА МНОЙ", "", 0.0f, 0.0f);
	check("Пока неиди за мной", "", 0.0f, 0.0f);
	check("Покане иди за мной", "", 0.0f, 0.0f);
	check("Пока иди за мной", "Пока иди за мной", 1.0f, 1.0f);
	check("Пока не иди за мной", "Пока не иди за мной", 1.0f, 1.0f);
	check("Пока иди за мною", "Пока иди за мной", 0.93f, 0.94f);

	// An undeclared negative, a different command or an extra word
	// cannot by itself suppress the subscriber's positive match.
	registry.SetVocabulary(ns, { "Рискуй" });
	check("Мирискуй", "Рискуй", 0.75f, 0.75f);
	registry.SetVocabulary(ns, { "Рискуй", "Нет, рискуй", "Не прыгай", "Не рискуй не надо" });
	check("Мирискуй", "Рискуй", 0.75f, 0.75f);
	registry.SetVocabulary(ns, { "НЕ\u0301,рискуй!", "Рискуй", "Не рискуй" });
	check("Мирискуй", "", 0.0f, 0.0f);
	check("Рискуй", "Рискуй", 1.0f, 1.0f);
	registry.SetVocabulary(ns, { "Не закрой дверь", "Закрой дверь" });
	check("Незак рой дверь", "", 0.0f, 0.0f);
	for (const auto* text : { "Мне закрой дверь", "Небо закрой дверь", "Нету закрой дверь",
			 "Закрой дверь мне", "Недалеко закрой дверь", "Закрой дверцу", "Ну закрой двер",
			 "Ты закрой дверь", "А закрой дверь" }) {
		check(text, "Закрой дверь", 0.50f, 0.99f);
	}
	registry.SetVocabulary(ns, { "Не иди домой", "Иди домой", "Иди не домой" });
	check("Неиди домой", "", 0.0f, 0.0f);
	check("Иди недомой", "", 0.0f, 0.0f);
	registry.SetVocabulary(ns, { "Иди домой", "Иди не домой", "Иди домой сейчас" });
	check("Иди недомой", "", 0.0f, 0.0f);  // no second choice on ambiguity
	registry.SetVocabulary(ns, { "Иди домой", "Иди не домой", "Иди недомой" });
	SpeechBroker::Utterance explicitPhrase;
	explicitPhrase.text = "Иди недомой";
	explicitPhrase.topic = "world";
	const auto exact = registry.Match(ns, explicitPhrase);
	if (exact.phrase != explicitPhrase.text || exact.score != 1.0f) {
		std::fprintf(stderr, "Exact declaration suppressed by a different pair\n");
		++failures;
	}

	// Keep the pre-existing folding of punctuation outside Russian negations.
	registry.SetVocabulary(ns, { "don't re-enter" });
	check("Dont reenter", "don't re-enter", 1.0f, 1.0f);
	// The accurate model can correct a preliminary result while the
	// window is open. Only a bid tied to a conflicting phrase expires.
	auto& store = SpeechBroker::UtteranceStore::Get();
	auto& auctioneer = SpeechBroker::Auctioneer::Get();
	const auto expect = [&](bool condition, const char* description) {
		if (!condition) {
			std::fprintf(stderr, "Refinement: %s\n", description);
			++failures;
		}
	};
	// Subscribers share the decoder vocabulary but make separate decisions.
	// Only the one that declared both readings has a reason to abstain.
	const std::string other = "Separate";
	registry.Subscribe(other, { "world" });
	registry.SetVocabulary(ns, { "Рискуй" });
	registry.SetVocabulary(other, { "Не рискуй", "Рискуй" });
	SpeechBroker::Utterance fused;
	fused.topic = "world";
	fused.text = "Мирискуй";
	const auto independent = registry.Audience(fused);
	expect(independent.size() == 1 && independent.front().ns == ns &&
	       independent.front().match.phrase == "Рискуй" && independent.front().match.score == 0.75f &&
	       registry.Match(other, fused).phrase.empty(), "shared a pair across subscribers");
	registry.SetVocabulary(other, { "Рискуй" });
	expect(registry.Audience(fused).size() == 2 && registry.Match(other, fused).pairedNe.empty(),
		"replacing the vocabulary left a stale pair");
	registry.Unsubscribe(other);

	registry.SetVocabulary(ns, { "Закрывай дверь", "Не закрывай дверь" });
	const auto revise = [&](const std::string& first, const std::string& final,
		                     bool shouldWin, std::vector<SpeechBroker::Alternative> alternatives = {},
		                     bool clearBeforeFinal = false) {
		SpeechBroker::Utterance initial;
		initial.text = first;
		initial.adapterRegistration = 37;
		initial.topic = "world";
		initial.score = 1.0f;
		const auto id = store.Add(initial);
		const auto match = registry.Match(ns, *store.Find(id));
		expect(match.score == 1.0f && store.AddBid(id, { ns, 1.0f, 0, true, match.phrase, match.pairedNe }), "first bid");
		if (clearBeforeFinal) {
			registry.ClearVocabulary(ns);
		}
		const auto before = store.Find(id);
		auto corrected = *before;
		corrected.text = final;
		corrected.isFinal = true;
		corrected.alternatives = std::move(alternatives);
		expect(store.Refine(id, corrected), "own revision rejected");
		expect(before->text == first && !before->isFinal, "changed immutable snapshot");
		auctioneer.Settle(id);
		const auto after = store.Find(id);
		expect(after->text == final && after->isFinal && after->bids.size() == 1 &&
		       after->bids.front().phrase == first && after->awarded, "lost final text or bid history");
		expect(shouldWin ? after->winners == std::vector<std::string>{ ns } && after->denied.empty()
		                 : after->winners.empty() && after->denied.contains(ns), "stale or missing award");
		expect(store.Refine(id, initial), "late update rejected");
		auctioneer.Settle(id);
		expect(store.Find(id)->outcome == after->outcome && store.Find(id)->winners == after->winners,
			"late refinement replayed a settled action");
	};
	revise("Закрывай дверь", "Не закрывай дверь.", false);
	revise("Не закрывай дверь", "Закрывай дверь.", false);
	revise("Не закрывай дверь", "Нет, закрывай дверь.", false);
	revise("Не закрывай дверь", "Закрывай не дверь.", false);
	revise("Закрывай дверь", "Закрывай дверь.", false, { { "Не закрывай дверь.", 0.45f } });
	revise("Не закрывай дверь", "НЕ закрывай двер.", true);
	revise("Закрывай дверь", "Закрывай двер.", true, { { "Закрывай дверь.", 0.65f } });
	// A later reading can still lack a standalone marker while one
	// alternative corrects it. Withdraw the bid made on the first text.
	registry.SetVocabulary(ns, { "Пока иди за мной", "Пока не иди за мной" });
	revise("Пока иди за мной", "ПОКО НИДИ ЗА МНОЙ", false, { { "Пока не иди за мной.", 0.2f } });
	revise("Пока иди за мной", "Пока иди за мною", true);
	revise("Пока иди за мной", "ПОКО НИДИ ЗА МНОЙ", false, {}, true);
	registry.SetVocabulary(ns, { "Рискуй", "Не рискуй" });
	revise("Рискуй", "Мирискуй.", false);
	registry.SetVocabulary(ns, { "Рискуй" });
	revise("Рискуй", "Мирискуй.", true);
	registry.SetVocabulary(ns, { "Дверьми хлопай", "Дверьми не хлопай" });
	revise("Дверьми хлопай", "Две ремени хвапой.", false, {}, true);
	registry.SetVocabulary(ns, { "Дверьми хлопай", "Дверьми не хлопай" });
	revise("Дверьми хлопай", "Дверьми же хлопай", true);
	registry.SetVocabulary(ns, { "Закрывай дверь", "Не закрывай дверь" });

	SpeechBroker::Utterance item;
	item.text = "Закрывай дверь";
	item.score = 1.0f;
	const auto id = store.Add(item);
	const auto old = store.Find(id);
	expect(store.AddBid(id, { ns, 1.0f, 0, true, item.text }), "attributed bid");
	expect(store.AddBid(id, { "Manual", 0.95f, 0, true, "" }), "manual bid");
	item.text = "Не закрывай дверь";
	item.engine = "second";
	item.isFinal = true;
	item.alternatives = { { "НЕ закрывай дверь!", 0.8f } };
	const auto considered = store.Find(id);
	expect(store.Refine(id, item), "second pass");
	expect(!store.SetOutcome(considered, { ns }, {}, "stale") && !store.Find(id)->awarded,
		"committed stale winner over a refinement");
	auto routing = *old;
	routing.topic = "world";
	expect(store.UpdateRouting(routing), "route update");
	const auto updated = store.Find(id);
	expect(updated->topic == "world" && updated->text == item.text && updated->isFinal &&
	       updated->engine == item.engine && updated->alternatives.size() == 1,
		"stale routing snapshot reverted recognition");
	auctioneer.Settle(id);
	const auto settled = store.Find(id);
	expect(settled->winners == std::vector<std::string>{ "Manual" } && settled->denied.contains(ns),
		"only the vocabulary bid should have been refused");
	expect(!store.SetOutcome(settled, { ns }, {}, "duplicate") && store.Find(id) == settled,
		"replaced a settled outcome");

	// Deterministically revise between the event and market publication.
	// External markets should all start their round with the latest text.
	struct Corrector final : SpeechBroker::Events::Sink
	{
		void Send(const std::string& event, const std::string&, float number) override
		{
			if (event == "SpeechBroker_Speech_Any") {
				SpeechBroker::Utterance correction;
				correction.text = "Не закрывай дверь";
				correction.isFinal = true;
				updated = SpeechBroker::UtteranceStore::Get().Refine(
					static_cast<std::int32_t>(number), correction);
			}
		}
		bool updated{ false };
	} corrector;
	auto& markets = SpeechBroker::MarketRegistry::Get();
	SpeechBrokerMarketAPI::MarketInfo info;
	info.id = "observer";
	std::vector<std::string> received;
	const auto observe = [](const SpeechBrokerMarketAPI::Packet& packet, void* user) {
		static_cast<std::vector<std::string>*>(user)->emplace_back(packet.isFinal ? packet.text : "");
	};
	expect(markets.Register(info, observe, &received), "market registration failed");
	SpeechBroker::Events::Install(&corrector);
	auctioneer.Offer(store.Add(*old));
	SpeechBroker::Scheduler::Get().Stop();
	SpeechBroker::Events::Install(nullptr);
	markets.Clear();
	expect(corrector.updated && received == std::vector<std::string>{ "Не закрывай дверь" },
		"market received an obsolete transcript after the notification");
	return failures == 0 ? 0 : 1;
}
