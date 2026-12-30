"""LOCAL TEST, and the check of deployment-plan.md section 15 ("DNS"): does a name that a container
looks up leave the machine? Run on the host as root while each container looks up a fresh name:

    dns_capture.py <seconds> <word>...     says which words were seen in packets to port 53

It prints the given words only, never another name that passes by."""

import socket
import struct
import sys
import time

seconds, words = float(sys.argv[1]), sys.argv[2:]
capture = socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.ntohs(0x0003))
capture.settimeout(0.2)
seen: set[str] = set()
end = time.time() + seconds
while time.time() < end:
    try:
        packet, (interface, *_) = capture.recvfrom(65535)
    except TimeoutError:
        continue
    if packet[0] >> 4 != 4 or packet[9] not in (6, 17):
        continue
    start = (packet[0] & 15) * 4
    # The question on its way to a name server that is not Docker's own (127.0.0.11).
    if struct.unpack("!H", packet[start + 2 : start + 4])[0] != 53 or packet[16] == 127:
        continue
    seen |= {word for word in words if word.encode() in packet}
for word in words:
    print("LEFT THE MACHINE" if word in seen else "not seen        ", word)
