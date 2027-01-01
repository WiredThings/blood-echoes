// SPDX-License-Identifier: GPL-2.0-or-later
// The held-lock channel must make progress with the main reader stalled. Every
// protection, including those past the old 160-entry limit, runs on the caller.
#include "remote/bb_control.h"
#include "remote/bb_protocol.h"
#include <cassert>
#include <chrono>
#include <memory>
#include <thread>
#include <unistd.h>

using namespace BbRemote;
int main() {
    alarm(10);
    auto block = std::make_unique<ControlBlock>();
    Channel::Init(&block->channel);
    Channel::Init(&block->locked);
    Channel main_front(&block->channel, Side::Frontend), main_back(&block->channel, Side::Backend);
    Channel locked_front(&block->locked, Side::Frontend), locked_back(&block->locked, Side::Backend);
    std::atomic<bool> blocked{}, release{};
    std::thread reader([&] {
        main_back.ReceiveOne([&](const Message&, auto&& reply) {
            blocked = true;
            while (!release) std::this_thread::yield();
            reply(nullptr, 0);
        }, [] { return false; });
    });
    std::thread first([&] { main_front.Call(MsgWriteFault, nullptr, 0, nullptr, 0); });
    while (!blocked) std::this_thread::yield();
    std::thread worker([&] {
        locked_back.ReceiveOne([](const Message& m, auto&& reply) {
            assert(m.type == MsgWriteFault && m.size == sizeof(FaultArgs));
            for (unsigned n = 1; n <= 512; ++n) {
                const ProtectArgs change{4096, 4096, ProtectTrap | 2, n & 1u, n};
                ResultReply applied{};
                assert(reply.Ask(MsgProtect, &change, sizeof(change), &applied, sizeof(applied))
                       == sizeof(applied));
                assert(applied.result == int(n));
            }
            const FaultReply done{1, 0};
            reply(&done, sizeof(done));
        }, [] { return false; });
    });
    const auto caller = std::this_thread::get_id();
    const FaultArgs args{4096, 0, 1, 1, 2, 0};
    FaultReply out{};
    unsigned seen = 0;
    const auto size = locked_front.Call(MsgWriteFault, &args, sizeof(args), &out, sizeof(out),
        [&](const Message& m, auto&& answer) {
            assert(std::this_thread::get_id() == caller);
            assert(m.type == MsgProtect && m.size == sizeof(ProtectArgs));
            ProtectArgs change{};
            std::memcpy(&change, m.data, sizeof(change));
            ++seen;
            assert(change.seq == seen && change.write == (seen & 1u));
            const ResultReply applied{int(seen), 0};
            answer(&applied, sizeof(applied));
        });
    assert(size == sizeof(out) && out.handled && seen == 512);
    release = true;
    first.join();
    reader.join();
    worker.join();
    alarm(0);
}
