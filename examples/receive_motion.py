"""Run before python app.py --motion-udp 9010. Prints one pose per datagram."""

import argparse
import json
import socket


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default=9010, type=int)
    args = parser.parse_args()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind(("127.0.0.1", args.port))
        while True:
            try:
                data = json.loads(sock.recv(4096))
                if data.get("schema") == "nu-pose/1":
                    print(data["board"], data["aligned_ms"], data["orientation"], data["gesture"])
            except (ValueError, AttributeError, KeyError):
                continue


if __name__ == "__main__":
    main()
