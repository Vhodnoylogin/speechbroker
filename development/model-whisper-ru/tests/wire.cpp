// Exercise the exact codec shared by the shim and its child, without loading a model.
#include "Wire.h"

#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

namespace
{
	using namespace WhisperRu::Wire;
	using Frame = std::vector<std::uint8_t>;

	void Require(bool condition, const char* message)
	{
		if (!condition) {
			throw std::runtime_error(message);
		}
	}

	template <class T>
	T RoundTrip(const Frame& packet, Type type, bool (*decode)(const std::uint8_t*, std::size_t, T&))
	{
		Header header;
		Require(DecodeHeader(packet.data(), packet.size(), header), "bad packet header");
		Require(header.type == static_cast<std::uint16_t>(type), "wrong type");
		Require(header.bodyBytes == packet.size() - kHeaderBytes, "wrong body size");
		const auto body = packet.data() + kHeaderBytes;
		T result{};
		Require(!decode(body, header.bodyBytes - 1, result), "accepted truncated body");
		Require(decode(body, header.bodyBytes, result), "rejected valid frame");
		return result;
	}

	void CheckText(const std::string& input, const std::string& expected)
	{
		Reply reply;
		reply.status = kStatusOk;
		reply.fragments.emplace_back().text = input;
		auto decoded = RoundTrip(EncodeReply(reply), Type::Reply, DecodeReply);
		Require(decoded.fragments.size() == 1 && decoded.fragments.front().text == expected,
			"reply differs from expected complete UTF-8 prefix");
		auto vocabulary = RoundTrip(EncodeVocabulary({ input, "следующая" }), Type::Vocabulary, DecodeVocabulary);
		Require(vocabulary.size() == 2 && vocabulary[0] == expected && vocabulary[1] == "следующая",
			"vocabulary was cut inside a character or damaged the next phrase");
	}

	void CheckBoundaries()
	{
		const auto limit = kMaxStringBytes - 1;
		CheckText("", "");
		CheckText("Закрой дверь.", "Закрой дверь.");
		CheckText(std::string(limit + 1, 'a'), std::string(limit, 'a'));
		for (const std::string character : { "я", "…", "🎤" }) {
			const auto exact = std::string(limit - character.size(), 'a') + character;
			CheckText(exact, exact);
			CheckText(exact + character, exact);
			for (std::size_t available = 1; available < character.size(); ++available) {
				const auto prefix = std::string(limit - available, 'a');
				CheckText(prefix + character + "x", prefix);
			}
		}
	}

	void CheckPackets()
	{
		Hello hello;
		hello.maxSamples = 320000;
		hello.modelId = "whisper-ru-small";
		hello.backend = "whisper.cpp";
		auto packet = EncodeHello(hello);
		auto ready = RoundTrip(packet, Type::Hello, DecodeHello);
		Require(ready.maxSamples == hello.maxSamples && ready.modelId == hello.modelId, "hello changed");
		Header header;
		Require(!DecodeHeader(packet.data(), kHeaderBytes - 1, header), "accepted short header");
		for (std::size_t index : { 0, 4, 11, 12 }) {
			auto damaged = packet;
			damaged[index] = 0xff;
			Require(!DecodeHeader(damaged.data(), damaged.size(), header), "accepted invalid header");
		}
		Request request;
		request.utteranceId = 27;
		request.serial = 4;
		request.samples = { -0.5f, 0.0f, 0.25f };
		auto audio = RoundTrip(EncodeRequest(request), Type::Request, DecodeRequest);
		Require(audio.samples == request.samples && audio.serial == request.serial, "changed audio");
		auto cancel = RoundTrip(EncodeCancel(27), Type::Cancel, DecodeCancel);
		Require(cancel == request.utteranceId, "wrong cancel ID");
		LogLine entry;
		entry.key = "message";
		entry.args = { "тест", "" };
		auto log = RoundTrip(EncodeLog(entry), Type::Log, DecodeLog);
		Require(log.key == entry.key && log.args == entry.args, "bad log arguments");
	}
}

int main()
{
	try {
		CheckBoundaries();
		CheckPackets();
		return 0;
	} catch (const std::exception& error) {
		std::cerr << error.what() << '\n';
		return 1;
	}
}
