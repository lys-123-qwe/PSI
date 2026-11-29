// BlazingFastPSI online phase, patched for the PSI demo.
//
// Upstream: https://github.com/BlazingFastPSI/BlazingFastPSI
// Pinned commit: e5eef38457c8df06cadb1988123a2b5976fd5af6
//
// This patch keeps the upstream protocol and hash table code intact.  It only
// replaces the hard-coded 0..N-1 inputs with file inputs and adds a JSON result
// so a local orchestrator can report honest timings.  The protocol output is
// the intersection cardinality, not the intersection elements.

#include "ttp.h"
#include "hash.h"
#include "inv.h"

#include "PackedArray.h"
#include <omp.h>

#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <unordered_set>
#include <vector>

using namespace emp;
using namespace std;

int port = 12345;
int party = ALICE;

struct Options {
    int port = 12345;
    int party = ALICE;
    int threads = THREADS;
    string host = "127.0.0.1";
    string input;
    string json_out;
    bool help = false;
};

static void usage() {
    cout << "Usage:\n"
         << "  alice 1 12345 [--input a.txt] [--json-out a.json] [--threads N]\n"
         << "  alice --party 2 --port 12345 --input b.txt --json-out b.json\n"
         << "\n"
         << "  --party      1/alice or 2/bob\n"
         << "  --port       TCP port (Alice listens, Bob connects)\n"
         << "  --host       Bob connects to this host (default 127.0.0.1)\n"
         << "  --input      one unsigned 32-bit element per line; # comments allowed\n"
         << "  --json-out   write one JSON result object to this file\n"
         << "  --threads    OpenMP threads (default " << THREADS << ")\n";
}

static string trim(const string& value) {
    size_t begin = value.find_first_not_of(" \t\r\n");
    if (begin == string::npos) return "";
    size_t end = value.find_last_not_of(" \t\r\n");
    return value.substr(begin, end - begin + 1);
}

static bool load_input_file(const string& path, vector<BT>& values, string& error) {
    ifstream input(path.c_str());
    if (!input) {
        error = "cannot open input file: " + path;
        return false;
    }

    unordered_set<uint32_t> seen;
    seen.reserve(1 << 20);
    string line;
    size_t line_no = 0;
    while (getline(input, line)) {
        ++line_no;
        string item = trim(line);
        if (item.empty() || item[0] == '#') continue;
        size_t consumed = 0;
        unsigned long long parsed = 0;
        try {
            parsed = stoull(item, &consumed, 10);
        } catch (const exception&) {
            ostringstream message;
            message << "invalid element at " << path << ":" << line_no;
            error = message.str();
            return false;
        }
        if (consumed != item.size() || parsed > 0xffffffffULL) {
            ostringstream message;
            message << "expected an unsigned 32-bit integer at " << path << ":" << line_no;
            error = message.str();
            return false;
        }
        if (!seen.insert(static_cast<uint32_t>(parsed)).second) continue;
        if (values.size() >= static_cast<size_t>(NELEMENTS)) {
            ostringstream message;
            message << "input exceeds the compiled limit of " << NELEMENTS << " elements";
            error = message.str();
            return false;
        }
        values.push_back(static_cast<BT>(parsed));
    }
    return true;
}

static string json_escape(const string& value) {
    ostringstream out;
    for (size_t i = 0; i < value.size(); ++i) {
        char ch = value[i];
        switch (ch) {
        case '\\': out << "\\\\"; break;
        case '"': out << "\\\""; break;
        case '\n': out << "\\n"; break;
        case '\r': out << "\\r"; break;
        case '\t': out << "\\t"; break;
        default: out << ch; break;
        }
    }
    return out.str();
}

static bool write_json(const string& path, const string& body) {
    ofstream output(path.c_str(), ios::out | ios::trunc);
    if (!output) return false;
    output << body << "\n";
    return true;
}

static int fail_with_json(const Options& options, int selected_party, const string& message) {
    cerr << "ERROR: " << message << endl;
    if (!options.json_out.empty()) {
        ostringstream body;
        body << "{\"ok\":false,\"available\":false,\"party\":" << selected_party
             << ",\"role\":\"" << (selected_party == ALICE ? "ALICE" : "BOB")
             << "\",\"error\":\"" << json_escape(message) << "\"}";
        write_json(options.json_out, body.str());
    }
    return 1;
}

int main(int argc, char** argv) {
    Options options;

    int index = 1;
    string parse_error;
    if (argc >= 3 && argv[1][0] != '-' && argv[2][0] != '-') {
        options.party = atoi(argv[1]);
        options.port = atoi(argv[2]);
        index = 3;
    }

    for (; index < argc && parse_error.empty(); ++index) {
        string flag = argv[index];
        auto missing_value = [&]() {
            parse_error = "missing value for " + flag;
        };
        if (flag == "--help" || flag == "-h") {
            options.help = true;
        } else if (flag == "--party") {
            if (++index >= argc) { missing_value(); break; }
            string value = argv[index];
            if (value == "1" || value == "alice" || value == "ALICE") {
                options.party = ALICE;
            } else if (value == "2" || value == "bob" || value == "BOB") {
                options.party = BOB;
            } else {
                parse_error = "party must be 1/alice or 2/bob";
            }
        } else if (flag == "--port") {
            if (++index >= argc) { missing_value(); break; }
            long value = strtol(argv[index], NULL, 10);
            if (value < 1 || value > 65535) parse_error = "port must be 1..65535";
            else options.port = static_cast<int>(value);
        } else if (flag == "--host") {
            if (++index >= argc) { missing_value(); break; }
            options.host = argv[index];
        } else if (flag == "--input") {
            if (++index >= argc) { missing_value(); break; }
            options.input = argv[index];
        } else if (flag == "--json-out") {
            if (++index >= argc) { missing_value(); break; }
            options.json_out = argv[index];
        } else if (flag == "--threads") {
            if (++index >= argc) { missing_value(); break; }
            long value = strtol(argv[index], NULL, 10);
            if (value < 1 || value > 256) parse_error = "threads must be 1..256";
            else options.threads = static_cast<int>(value);
        } else {
            parse_error = "unknown option: " + flag;
        }
    }

    if (!parse_error.empty()) return fail_with_json(options, options.party, parse_error);
    if (options.help) {
        usage();
        return 0;
    }

    party = options.party;
    port = options.port;
    omp_set_num_threads(options.threads);

    vector<BT> input;
    if (!options.input.empty()) {
        string error;
        if (!load_input_file(options.input, input, error)) {
            return fail_with_json(options, party, error);
        }
    } else {
        input.resize(static_cast<size_t>(NELEMENTS));
        for (size_t i = 0; i < static_cast<size_t>(NELEMENTS); ++i) {
            input[i] = static_cast<BT>(i);
        }
    }
    const size_t input_count = input.size();

    cout << "Buckets: " << BUCKETS << ", BETA: " << BETA
         << ", #Hash elements: " << HASHELEMENTS << ", modulus: " << MODULUS << endl;
    cout << "Role: " << (party == ALICE ? "ALICE" : "BOB")
         << ", input elements: " << input_count
         << ", compiled limit: " << NELEMENTS << endl;

    BT *sA = (BT *) calloc(1, BUCKETS * sizeof(BT));
    BT *rA = (BT *) calloc(1, BETA * BUCKETS * sizeof(BT));
    PackedArray* toBobPacked = NULL;
    BT *aliceCuckooTable = NULL;
    BT *toBob = NULL;
    BT *fromBob = NULL;
    PackedArray* fromBobPacked = NULL;

    BT *INV = (BT*) calloc(1, MODULUS * sizeof(BT));
    BT *bobTable = NULL;
    BT *rB = (BT *) calloc(1, BETA * BUCKETS * sizeof(BT));
    BT *sB = (BT *) calloc(1, BETA * BUCKETS * sizeof(BT));
    PackedArray* fromAlicePacked = NULL;
    BT *fromAlice = NULL;
    PackedArray* toAlicePacked = NULL;

    auto quad = clock_start();
    if (party == BOB) {
        computeInverses(INV);
        cout << "Computing inverses in " << time_from(quad) / 1000 << " ms" << endl;
    }
    cout << "Computing triples " << flush;
    quad = clock_start();
    computeTriples(rA, sA, rB, sB);
    cout << "in " << time_from(quad) / 1000 << " ms" << endl;

    if (party == ALICE) {
        free(rB);
        free(sB);
        free(INV);
    } else {
        free(rA);
        free(sA);
    }

    block seed = makeBlock(7, 8);
    PRG prg;
    prg.reseed(&seed);

    BT *h1 = (BT *) calloc(1, HASHELEMENTS * sizeof(BT));
    BT *h2 = (BT *) calloc(1, HASHELEMENTS * sizeof(BT));
    BT *h3 = (BT *) calloc(1, HASHELEMENTS * sizeof(BT));

    cout << "Preparing hash functions..." << endl;
    auto hashFTime = clock_start();
    computeHashFunctions(prg, h1, h2, h3);
    cout << "Time to prepare hash functions: " << time_from(hashFTime) / 1000 << " ms" << endl;

    double hashing = 0.0;
    double CPUTime = 0.0;
    long long intersection = -1;

    if (party == ALICE) {
        toBobPacked = PackedArray_create(BITS, BUCKETS);
        aliceCuckooTable = (BT *) calloc(1, BUCKETS * sizeof(BT));
        toBob = (BT *) calloc(1, BUCKETS * sizeof(BT));
        fromBob = (BT *) calloc(1, BETA * BUCKETS * sizeof(BT));
        fromBobPacked = PackedArray_create(BITS, BETA * BUCKETS);

        cuckooEntry **bufAliceCuckooTable =
            (cuckooEntry **) calloc(1, BUCKETS * sizeof(cuckooEntry*));

        auto start = clock_start();
        computeCuckoo(input.data(), h1, h2, h3, bufAliceCuckooTable, input_count);

        for (size_t i = 0; i < BUCKETS; ++i) {
            if (bufAliceCuckooTable[i] != NULL) {
                aliceCuckooTable[i] = (bufAliceCuckooTable[i])->value;
            } else {
                aliceCuckooTable[i] = 3 * HASHELEMENTS;
            }
        }

        hashing = time_from(start);
        CPUTime += hashing;
        cout << "Alice Cuckoo hashing time: " << hashing / 1000 << " ms" << endl;

        free(h1);
        free(h2);
        free(h3);
        free(bufAliceCuckooTable);

        double elapsed = 0.0;
        start = clock_start();
        for (size_t i = 0; i < BUCKETS; ++i) {
            toBob[i] = (sA[i] - aliceCuckooTable[i] + MODULUS) % MODULUS;
        }
        PackedArray_pack(toBobPacked, 0, toBob, BUCKETS);
        elapsed = time_from(start);
        CPUTime += elapsed;
        cout << "Alice sA - H(x) time: " << elapsed / 1000 << " ms" << endl;

        free(aliceCuckooTable);
    } else {
        bobTable = (BT *) calloc(1, BETA * BUCKETS * sizeof(BT));
        fromAlicePacked = PackedArray_create(BITS, BUCKETS);
        fromAlice = (BT *) calloc(1, BUCKETS * sizeof(BT));
        toAlicePacked = PackedArray_create(BITS, BETA * BUCKETS);

        bucket *_bobTable = (bucket*) calloc(1, BUCKETS * sizeof(bucket));
        auto t = clock_start();
        computeHash(input.data(), h1, h2, h3, _bobTable, bobTable, input_count);
        hashing = time_from(t);
        CPUTime += hashing;
        cout << "Bob hashing: " << hashing / 1000 << " ms" << endl;

        free(h1);
        free(h2);
        free(h3);
        free(_bobTable);
    }

    cout << "Connecting..." << endl;
    double total_time = 0.0;
    auto ttime_including_idle = clock_start();
    NetIO* io = new NetIO(party == ALICE ? nullptr : options.host.c_str(), port);

    if (party == ALICE) {
        size_t myLength = 4 * PackedArray_bufferSize(toBobPacked);
        cout << "Alice sending " << myLength << " Bytes" << endl;
        io->sync();

        ttime_including_idle = clock_start();
        auto start = clock_start();
        mySend(io, (char*) toBobPacked, myLength);
        auto elapsed = time_from(start);
        total_time += elapsed;
        cout << "Alice sent in " << elapsed / 1000 << " ms" << endl;
        free(toBobPacked);

        myLength = 4 * PackedArray_bufferSize(fromBobPacked);
        cout << "Alice receiving " << myLength << " Bytes" << endl;
        io->sync();
        start = clock_start();
        myRecv(io, (char*) fromBobPacked, myLength);

        auto pack = clock_start();
        PackedArray_unpack(fromBobPacked, 0, fromBob, BETA * BUCKETS);
        CPUTime += time_from(pack);

        elapsed = time_from(start);
        total_time += elapsed;
        cout << "Alice received in " << elapsed / 1000 << " ms" << endl;
        free(fromBobPacked);

        start = clock_start();
        size_t match = 0;
        #pragma omp parallel for reduction(+:match)
        for (size_t i = 0; i < BUCKETS; ++i) {
            for (size_t j = 0; j < BETA; ++j) {
                if (rA[i * BETA + j] == fromBob[i * BETA + j]) {
                    match++;
                }
            }
        }
        elapsed = time_from(start);
        total_time += elapsed;
        CPUTime += elapsed;
        intersection = static_cast<long long>(match);
        cout << "Alice computes intersection in " << elapsed / 1000
             << " ms, size " << match << endl;
    } else {
        size_t myLength = 4 * PackedArray_bufferSize(fromAlicePacked);
        cout << "Bob receiving " << myLength << " Bytes" << endl;
        io->sync();

        ttime_including_idle = clock_start();
        auto start = clock_start();
        myRecv(io, (char *) fromAlicePacked, myLength);

        auto unpack = clock_start();
        PackedArray_unpack(fromAlicePacked, 0, fromAlice, BUCKETS);
        auto elapsed = time_from(start);
        CPUTime += time_from(unpack);
        total_time += elapsed;
        cout << "Bob received in " << elapsed / 1000 << " ms" << endl;
        free(fromAlicePacked);

        start = clock_start();
        bobsOperations(bobTable, fromAlice, rB, sB, INV);
        PackedArray_pack(toAlicePacked, 0, bobTable, BETA * BUCKETS);
        elapsed = time_from(start);
        total_time += elapsed;
        CPUTime += elapsed;
        cout << "Bob computes answer in " << elapsed / 1000 << " ms" << endl;

        free(fromAlice);
        free(bobTable);

        myLength = 4 * PackedArray_bufferSize(toAlicePacked);
        cout << "Bob sending " << myLength << " Bytes" << endl;
        io->sync();
        start = clock_start();
        mySend(io, (char*) toAlicePacked, myLength);
        elapsed = time_from(start);
        total_time += elapsed;
        cout << "Bob sent in " << elapsed / 1000 << " ms" << endl;
        free(toAlicePacked);
    }

    const double wall_s = time_from(ttime_including_idle) / 1000000.0;
    const double elapsed_s = total_time / 1000000.0;
    const double hashing_s = hashing / 1000000.0;
    const double cpu_s = CPUTime / 1000000.0;
    const uint64_t io_counter_bytes = static_cast<uint64_t>(io->counter);

    cout << "Total time for party " << myName << ": " << total_time / 1000
         << " ms, io counter: " << io_counter_bytes << " Byte" << endl;
    cout << "Total time including waiting for " << myName << ": "
         << time_from(ttime_including_idle) / 1000 << " ms" << endl;
    cout << "CPU time for " << myName << ": " << CPUTime / 1000 << " ms" << endl;
    cout << "Total time including waiting and hashing for " << myName << ": "
         << (time_from(ttime_including_idle) + hashing) / 1000 << " ms" << endl;

    ostringstream body;
    body << fixed << setprecision(6);
    body << "{"
         << "\"ok\":true,"
         << "\"available\":true,"
         << "\"party\":" << party << ","
         << "\"role\":\"" << (party == ALICE ? "ALICE" : "BOB") << "\","
         << "\"n_limit\":" << NELEMENTS << ","
         << "\"input_count\":" << input_count << ","
         << "\"intersection\":" << intersection << ","
         << "\"elapsed_s\":" << elapsed_s << ","
         << "\"wall_s\":" << wall_s << ","
         << "\"hashing_s\":" << hashing_s << ","
         << "\"cpu_s\":" << cpu_s << ","
         << "\"io_counter_bytes\":" << io_counter_bytes << ","
         << "\"threads\":" << options.threads << ","
         << "\"protocol\":\"BlazingFastPSI online phase\","
         << "\"security\":\"semi-honest; locally simulated TTP correlated randomness\","
         << "\"result_scope\":\"intersection cardinality only\""
         << "}";

    if (!options.json_out.empty()) {
        if (!write_json(options.json_out, body.str())) {
            delete io;
            return fail_with_json(options, party, "cannot write json output: " + options.json_out);
        }
    } else {
        cout << body.str() << endl;
    }

    delete io;
    return 0;
}
