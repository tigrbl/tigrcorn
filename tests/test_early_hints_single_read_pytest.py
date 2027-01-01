from __future__ import annotations

import socket
from unittest.mock import Mock

from examples.advanced_delivery.client_http1 import _read_response


INTERIM_HEAD = b'HTTP/1.1 103 Early Hints\r\nlink: </style.css>; rel=preload; as=style\r\n\r\n'
FINAL_HEAD = b'HTTP/1.1 200 OK\r\ncontent-type: text/plain\r\ncontent-length: 5\r\n\r\n'
FINAL_BODY = b'hello'


def test_103_and_200_in_one_read_parsed_separately():
    sock = Mock(spec=socket.socket)
    sock.recv.side_effect = [INTERIM_HEAD + FINAL_HEAD + FINAL_BODY]

    interim_head, interim_headers, interim_body, rest = _read_response(sock)
    assert interim_head == INTERIM_HEAD
    assert interim_headers[b'link'] == b'</style.css>; rel=preload; as=style'
    assert interim_body == b''
    assert rest == FINAL_HEAD + FINAL_BODY

    final_head, final_headers, final_body, remaining = _read_response(sock, initial=rest)
    assert final_head == FINAL_HEAD
    assert final_headers[b'content-length'] == b'5'
    assert final_body == FINAL_BODY
    assert remaining == b''
    assert sock.recv.call_count == 1


def test_header_split_across_reads_still_parses():
    sock = Mock(spec=socket.socket)
    sock.recv.side_effect = [
        b'HTTP/1.1 103 Early Hints\r\nlink: </st',
        b'yle.css>; rel=preload; as=style\r\n\r\n',
    ]

    head, headers, body, rest = _read_response(sock)
    assert head == INTERIM_HEAD
    assert headers[b'link'] == b'</style.css>; rel=preload; as=style'
    assert body == b''
    assert rest == b''
    assert sock.recv.call_count == 2
