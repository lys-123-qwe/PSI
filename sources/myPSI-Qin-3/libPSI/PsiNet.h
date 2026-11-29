#pragma once

// Network configuration shared by the Qin-3 sender/receiver.
//
// The original 2023 code hard-coded localhost in several places.  The demo
// needs to run P0/P1/P2 on different machines, so every endpoint is derived
// from these environment variables:
//
//   MYPSI_PORT_BASE   base port (default 1200)
//   MYPSI_ROLE        local role 0/1/2 (unset = legacy single-machine mode)
//   MYPSI_HOST_P0     reachable address of P0
//   MYPSI_HOST_P1     reachable address of P1
//   MYPSI_HOST_P2     reachable address of P2
//   MYPSI_BIND_HOST   address a server socket binds to (default 0.0.0.0)
//
// Ports 12/13 are P0 -> P1/P2.  Ports 112/113 are the P1 <-> P2 share
// exchange.  A server endpoint binds locally; a client endpoint connects to
// the peer that owns the port.  When MYPSI_HOST_* are unset, the old
// localhost behaviour is preserved exactly.

#include <cstdlib>
#include <cstring>
#include <string>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <arpa/inet.h>
#include <netdb.h>
#include <netinet/in.h>
#include <sys/socket.h>
#endif

namespace psi_net
{
    inline int envInt(const char* name, int fallback)
    {
        const char* value = std::getenv(name);
        if (value == nullptr || *value == '\0') return fallback;
        char* end = nullptr;
        long parsed = std::strtol(value, &end, 10);
        if (end == value || *end != '\0') return fallback;
        return static_cast<int>(parsed);
    }

    inline std::string envString(const char* name, const std::string& fallback)
    {
        const char* value = std::getenv(name);
        return (value == nullptr || *value == '\0') ? fallback : std::string(value);
    }

    inline int portBase()
    {
        static int base = []() {
            int parsed = envInt("MYPSI_PORT_BASE", 1200);
            if (parsed < 1024 || parsed > 64000) parsed = 1200;
            return parsed;
        }();
        return base;
    }

    inline int localRole()
    {
        static int role = []() {
            int parsed = envInt("MYPSI_ROLE", -1);
            return (parsed < 0 || parsed > 2) ? -1 : parsed;
        }();
        return role;
    }

    inline std::string hostForRole(int role)
    {
        switch (role)
        {
        case 0: return envString("MYPSI_HOST_P0", "127.0.0.1");
        case 1: return envString("MYPSI_HOST_P1", "127.0.0.1");
        case 2: return envString("MYPSI_HOST_P2", "127.0.0.1");
        default: return "127.0.0.1";
        }
    }

    inline std::string bindHost()
    {
        return envString("MYPSI_BIND_HOST", "0.0.0.0");
    }

    inline bool isServerEndpoint(int offset, int role)
    {
        if (offset == 12) return role == 1;
        if (offset == 13) return role == 2;
        if (offset == 112) return role == 1;
        if (offset == 113) return role == 2;
        return false;
    }

    inline int peerRole(int offset, int role)
    {
        if (offset == 12 && role == 0) return 1;
        if (offset == 13 && role == 0) return 2;
        if (offset == 112 && role == 2) return 1;
        if (offset == 113 && role == 1) return 2;
        return -1;
    }

    inline std::string endpoint(int offset)
    {
        int role = localRole();
        if (role < 0)
        {
            // Legacy single-machine invocation: keep the original spelling.
            return "localhost:" + std::to_string(portBase() + offset);
        }
        std::string host;
        if (isServerEndpoint(offset, role))
        {
            host = bindHost();
        }
        else
        {
            int peer = peerRole(offset, role);
            host = (peer >= 0) ? hostForRole(peer) : hostForRole(role);
        }
        return host + ":" + std::to_string(portBase() + offset);
    }

    inline std::string genericPeerHost()
    {
        return envString("MYPSI_PEER_HOST", "127.0.0.1");
    }

    inline std::string resolveIPv4(const std::string& host)
    {
        addrinfo hints;
        std::memset(&hints, 0, sizeof(hints));
        hints.ai_family = AF_INET;
        hints.ai_socktype = SOCK_STREAM;
        addrinfo* result = nullptr;
        if (getaddrinfo(host.c_str(), nullptr, &hints, &result) != 0 || result == nullptr)
        {
            return host;
        }
        char buffer[INET_ADDRSTRLEN] = {0};
        sockaddr_in* address = reinterpret_cast<sockaddr_in*>(result->ai_addr);
#ifdef _WIN32
        InetNtopA(AF_INET, &address->sin_addr, buffer, sizeof(buffer));
#else
        inet_ntop(AF_INET, &address->sin_addr, buffer, sizeof(buffer));
#endif
        freeaddrinfo(result);
        return buffer[0] ? std::string(buffer) : host;
    }
}
