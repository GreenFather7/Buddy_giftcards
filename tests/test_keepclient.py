"""Соединения с Telegram при массовой отправке: берём снова, обрыв не даёт повтора, отказ в соединении — письмо не ушло.

Запуск: python3 -m unittest discover -s tests
"""
import http.client
import http.server
import json
import os
import socket
import sys
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dashboard import keepclient, sender  # noqa: E402


class Telegram(http.server.ThreadingHTTPServer):
    """Поддельный Telegram: считает соединения; reply(payload) → (код, ответ), None — оборвать, не ответив."""
    daemon_threads = True

    def __init__(self, reply):
        self.reply, self.opened, self.got, self.drop_after = reply, 0, [], False
        super().__init__(("127.0.0.1", 0), Handler)

    def get_request(self):
        self.opened += 1
        return super().get_request()


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.got.append((self.path, payload))
        answer = self.server.reply(payload)
        if answer is None:
            self.close_connection = True
            return
        body = json.dumps(answer[1]).encode("utf-8")
        self.send_response(answer[0])
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.server.drop_after:             # ответил и молча закрыл — как Telegram после простоя
            self.close_connection = True

    def log_message(self, *args):
        pass


class KeepClientTest(unittest.TestCase):
    def serve(self, reply):
        server = Telegram(reply)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        client = keepclient.KeepClient("СЕКРЕТ".encode().hex(), timeout=2,
                                       connect=lambda wait: http.client.HTTPConnection("127.0.0.1", port, timeout=wait))
        self.addCleanup(lambda: [conn.close() for conn, _ in client._idle])
        return server, client

    def error(self, client, payload=None):
        with self.assertRaises(sender.TelegramError) as caught:
            client.call("sendRichMessage", payload)
        return caught.exception

    def test_one_connection_serves_many_letters(self):
        server, client = self.serve(lambda p: (200, {"ok": True, "result": p["chat_id"]}))
        self.assertEqual([client.call("sendRichMessage", {"chat_id": i}) for i in range(20)], list(range(20)))
        self.assertEqual((server.opened, len(server.got)), (1, 20))

    def test_connection_closed_by_telegram_is_replaced_without_losing_a_letter(self):
        server, client = self.serve(lambda p: (200, {"ok": True, "result": p["chat_id"]}))
        server.drop_after = True
        for i in range(5):
            self.assertEqual(client.call("sendRichMessage", {"chat_id": i}), i)
            conn = client._idle[-1][0]
            conn.sock.settimeout(2)
            self.assertEqual(conn.sock.recv(1, socket.MSG_PEEK), b"")     # дождались закрытия с той стороны
        self.assertEqual(len(server.got), 5)

    def test_refusals_carry_code_text_and_wait(self):
        answers = {1: (403, {"ok": False, "description": "Forbidden: bot was blocked by the user"}),
                   2: (429, {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 7}}),
                   3: (502, {})}
        server, client = self.serve(lambda p: answers[p["chat_id"]])
        blocked, many, down = (self.error(client, {"chat_id": i}) for i in (1, 2, 3))
        self.assertEqual((blocked.code, sender.blocked(blocked)), (403, "заблокировал бота"))
        self.assertEqual((many.code, many.retry_after, down.code), (429, 7, 502))
        self.assertEqual(server.opened, 1)                        # отказ соединения не портит

    def test_broken_answer_means_maybe_delivered_and_is_not_repeated(self):
        server, client = self.serve(lambda p: None)
        self.assertEqual(self.error(client, {"chat_id": 1}).code, sender.TIMEOUT)
        self.assertEqual(len(server.got), 1)

    def test_no_connection_is_tried_again_and_reported_as_not_sent(self):
        tries = []

        class Dead(http.client.HTTPConnection):
            def connect(self):
                tries.append(1)
                raise ConnectionRefusedError("нет")

        client = keepclient.KeepClient("секрет", connect=lambda wait: Dead("127.0.0.1", 1, timeout=wait))
        exc = self.error(client)
        self.assertEqual((exc.code, len(tries)), (0, keepclient.CONNECT_TRIES))
        self.assertNotIn("секрет", str(exc))


if __name__ == "__main__":
    unittest.main()
