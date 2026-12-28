from __future__ import annotations

import unittest

from examples.advanced_delivery.client_http1 import _read_response


class _FakeSocket:
    """In-memory socket stand-in that feeds recv() from a fixed chunk list."""

    def __init__(self, chunks):
        self._chunks = list(chunks)

    def recv(self, n):
        if not self._chunks:
            return b''
        return self._chunks.pop(0)


INTERIM_HEAD = b'HTTP/1.1 103 Early Hints\r\nlink: </style.css>; rel=preload; as=style\r\n\r\n'
FINAL_HEAD = b'HTTP/1.1 200 OK\r\ncontent-type: text/plain\r\ncontent-length: 5\r\n\r\n'
FINAL_BODY = b'hello'


class ClientHTTP1SingleReadTests(unittest.TestCase):
    def test_103_and_200_in_one_read_parsed_separately(self):
        sock = _FakeSocket([INTERIM_HEAD + FINAL_HEAD + FINAL_BODY])
        interim_head, interim_headers, interim_body, rest = _read_response(sock)
        self.assertIn(b'103 Early Hints', interim_head)
        self.assertEqual(interim_body, b'')
        self.assertEqual(interim_headers[b'link'], b'</style.css>; rel=preload; as=style')

        final_head, final_headers, final_body, remaining = _read_response(sock, initial=rest)
        self.assertIn(b'200 OK', final_head)
        self.assertEqual(final_headers[b'content-length'], b'5')
        self.assertEqual(final_body, FINAL_BODY)
        self.assertEqual(remaining, b'')

    def test_header_split_across_reads_still_parses(self):
        chunk1 = b'HTTP/1.1 103 Early Hints\r\nlink: </st'
        chunk2 = b'yle.css>; rel=preload; as=style\r\n\r\n'
        sock = _FakeSocket([chunk1, chunk2])
        head, headers, body, rest = _read_response(sock)
        self.assertIn(b'103 Early Hints', head)
        self.assertEqual(body, b'')
        self.assertEqual(headers[b'link'], b'</style.css>; rel=preload; as=style')
        self.assertEqual(rest, b'')


if __name__ == '__main__':  # pragma: no cover
    unittest.main()
