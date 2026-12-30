#include "SubscriptionRegistry.h"

#include "Utterance.h"

#include <algorithm>
#include <cctype>

namespace SpeechBroker
{
	Text::Normalized SubscriptionRegistry::ForVocabulary(const Utterance& a_utterance)
	{
		auto heard = Text::Normalize(a_utterance.text);
		for (const auto& alternative : a_utterance.alternatives) {
			const auto other = Text::Normalize(alternative.text);
			if (!other.text.empty() && other.negations != heard.negations) {
				// Never guess which reading lost or added a negation. Leave
				// both available to subscribers, with no vocabulary match.
				return {};
			}
		}
		return heard;
	}

	SubscriptionRegistry& SubscriptionRegistry::Get()
	{
		static SubscriptionRegistry instance;
		return instance;
	}

	void SubscriptionRegistry::Subscribe(const std::string& a_ns, std::vector<std::string> a_topics)
	{
		std::scoped_lock lock(_mutex);
		_entries[a_ns].topics = std::move(a_topics);
	}

	std::int32_t SubscriptionRegistry::DeclaredCostClass(const std::string& a_ns) const
	{
		const std::lock_guard lock(_mutex);
		const auto            at = _entries.find(a_ns);
		return at == _entries.end() ? 0 : at->second.costClass;
	}

	void SubscriptionRegistry::Declare(const std::string& a_ns, std::int32_t a_costClass,
		bool a_revocable)
	{
		std::scoped_lock lock(_mutex);
		auto& entry = _entries[a_ns];
		entry.costClass = a_costClass;
		entry.revocable = a_revocable;
	}

	void SubscriptionRegistry::Unsubscribe(const std::string& a_ns)
	{
		std::scoped_lock lock(_mutex);
		_entries.erase(a_ns);
	}

	void SubscriptionRegistry::SetActive(const std::string& a_ns, bool a_active)
	{
		std::scoped_lock lock(_mutex);
		_entries[a_ns].active = a_active;
	}

	void SubscriptionRegistry::SetVocabulary(const std::string& a_ns, std::vector<std::string> a_phrases)
	{
		std::vector<Phrase> prepared;
		prepared.reserve(a_phrases.size());
		std::vector<Text::PairKey> keys(a_phrases.size());
		std::unordered_map<std::u32string, std::vector<std::size_t>> negatives;
		for (auto& phrase : a_phrases) {
			auto& key = keys[prepared.size()];
			auto normalized = Text::Normalize(phrase, &key);
			if (normalized.negations.size() == 1 && normalized.negations.front().second == Text::Negation::Ne) {
				auto& positions = negatives[key.words];
				if (std::find(positions.begin(), positions.end(), key.beforeNe) == positions.end()) {
					positions.push_back(key.beforeNe);
				}
			}
			prepared.push_back(Phrase{ std::move(phrase), std::move(normalized), {} });
		}
		// Pair only within this registration. A different subscriber's
		// vocabulary must not suppress commands for this one.
		for (std::size_t i = 0; i < prepared.size(); ++i) {
			if (prepared[i].normalized.negations.empty()) {
				const auto found = negatives.find(keys[i].words);
				if (found != negatives.end()) {
					prepared[i].pairedNe = found->second;
				}
			}
		}

		std::scoped_lock lock(_mutex);
		_entries[a_ns].vocabulary = std::move(prepared);
	}

	void SubscriptionRegistry::ClearVocabulary(const std::string& a_ns)
	{
		std::scoped_lock lock(_mutex);
		_entries[a_ns].vocabulary.clear();
	}

	VocabularyMatch SubscriptionRegistry::BestOf(const Entry& a_entry,
		const Text::Normalized& a_text)
	{
		VocabularyMatch best;
		const Phrase* selected = nullptr;
		float           second = 0.0f;

		for (const auto& phrase : a_entry.vocabulary) {
			const auto score = Text::Similarity(a_text, phrase.normalized);
			if (score > best.score) {
				second = best.score;
				best.score = score;
				selected = &phrase;
			} else if (score > second) {
				second = score;
			}
		}

		if (!selected || Text::AmbiguousNe(a_text, selected->normalized, selected->pairedNe)) {
			// No fallback to a less similar command on an ambiguous reading.
			return {};
		}
		best.phrase = selected->text;
		best.pairedNe = selected->pairedNe;
		best.margin = best.score - second;
		return best;
	}

	bool SubscriptionRegistry::Hears(const Entry& a_entry, const std::string& a_topic)
	{
		for (const auto& mine : a_entry.topics) {
			if (mine == "any" || mine == a_topic) {
				return true;
			}
			// A channel arrives as a topic of the form "channel:<name>".
			if (mine == "channel" && a_topic.rfind("channel:", 0) == 0) {
				return true;
			}
		}
		return false;
	}

	VocabularyMatch SubscriptionRegistry::Match(const std::string& a_ns, const Utterance& a_utterance) const
	{
		const auto text = ForVocabulary(a_utterance);
		if (text.text.empty()) {
			return {};
		}
		std::scoped_lock lock(_mutex);

		auto it = _entries.find(a_ns);
		if (it == _entries.end()) {
			return VocabularyMatch{};
		}
		return BestOf(it->second, text);
	}

	std::vector<Listener> SubscriptionRegistry::Audience(const Utterance& a_utterance) const
	{
		std::vector<Listener> out;
		const auto text = ForVocabulary(a_utterance);
		if (text.text.empty()) {
			return out;
		}

		std::scoped_lock lock(_mutex);

		for (const auto& [ns, entry] : _entries) {
			if (!entry.active || entry.vocabulary.empty() || !Hears(entry, a_utterance.topic)) {
				continue;
			}
			auto match = BestOf(entry, text);
			if (match.score <= 0.0f) {
				continue;
			}
			out.push_back(Listener{ ns, std::move(match), entry.costClass, entry.revocable });
		}

		std::sort(out.begin(), out.end(),
			[](const Listener& a, const Listener& b) { return a.ns < b.ns; });
		return out;
	}

	std::vector<std::string> SubscriptionRegistry::Namespaces() const
	{
		std::scoped_lock lock(_mutex);
		std::vector<std::string> out;
		out.reserve(_entries.size());
		for (const auto& entry : _entries) {
			out.push_back(entry.first);
		}
		std::sort(out.begin(), out.end());
		return out;
	}

	std::vector<std::string> SubscriptionRegistry::TopicsOf(const std::string& a_ns) const
	{
		std::scoped_lock lock(_mutex);
		auto it = _entries.find(a_ns);
		return it == _entries.end() ? std::vector<std::string>{} : it->second.topics;
	}

	std::vector<std::string> SubscriptionRegistry::MergedVocabulary() const
	{
		std::scoped_lock lock(_mutex);
		std::vector<std::string> out;
		for (const auto& entry : _entries) {
			if (!entry.second.active) {
				continue;
			}
			for (const auto& phrase : entry.second.vocabulary) {
				out.push_back(phrase.text);
			}
		}
		std::sort(out.begin(), out.end());
		out.erase(std::unique(out.begin(), out.end()), out.end());
		return out;
	}

	std::size_t SubscriptionRegistry::Count() const
	{
		std::scoped_lock lock(_mutex);
		return _entries.size();
	}
}
