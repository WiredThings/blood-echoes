"""Compile the production queue and blob operations on local data, with no sockets."""
from pathlib import Path
import subprocess
import tempfile
import unittest

NET = Path(__file__).resolve().parents[1] / "vendor/bbnet"


def function(text, signature):
    start = text.index(signature)
    return text[start:text.index("\n}", start) + 2]


class ReceiveLimits(unittest.TestCase):
    def test_local_messages(self):
        client = (NET / "vendor/shadps4/shadnet/client.cpp").read_text()
        net = (NET / "thd/thd_net.cpp").read_text()
        source = r"""
#include <cassert>
#include <chrono>
#include <cstdint>
#include <deque>
#include <iterator>
#include <map>
#include <string>
#include <vector>
using u8 = std::uint8_t;
using u32 = std::uint32_t;
struct ShadNetClient {
    static u32 GetLE32(const u8*);
    static std::string ExtractBlob(const std::vector<u8>&, int);
};
struct UdpPort { std::map<std::uint64_t, std::chrono::steady_clock::time_point> heard; };
"""
        source += function(client, "u32 ShadNetClient::GetLE32") + "\n"
        source += function(client, "std::string ShadNetClient::ExtractBlob") + "\n"
        source += net[net.index("constexpr std::size_t kMaxQueued"):net.index("// A hole-punch probe:")]
        source += """
int main() {
    UdpPort port;
    for (unsigned i = 0; i < 1024; ++i) note_heard(port, i);
    port.heard[7] -= std::chrono::minutes(2);
    note_heard(port, 1024);
    assert(port.heard.size() == 1024 && !port.heard.contains(7));
    port.heard[8] -= std::chrono::seconds(1);
    note_heard(port, 1025);
    assert(port.heard.size() == 1024 && !port.heard.contains(8));
    struct Queue { std::deque<int> q; } queue;
    auto* q = &queue;
    for (int dg = 0; dg < 300; ++dg) {
"""
        source += net[net.index("if (q->q.size()"):net.index("\n        }\n        q->cv.notify_all();")]
        source += """
    }
    assert(q->q.size() == 256 && q->q.front() == 44 && q->q.back() == 299);
    auto read = ShadNetClient::ExtractBlob;
    std::vector<u8> data{0, 2, 0, 0, 0, 'o', 'k'};
    assert(read(data, 1) == "ok");
    assert(read(data, -1).empty() && read(data, 4).empty() && read(data, 8).empty());
    data.pop_back();
    assert(read(data, 1).empty());
    assert(read({0, 0, 0, 128}, 0).empty());
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "net-limits"
            subprocess.run(["clang++", "-std=c++20", "-x", "c++", "-", "-o", exe],
                           input=source, text=True, check=True)
            subprocess.run([exe], check=True)
