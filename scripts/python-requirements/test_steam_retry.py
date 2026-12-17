import importlib.util
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch


SCRIPT = Path(__file__).resolve().parents[1] / "update-myhours-unified.py"
spec = importlib.util.spec_from_file_location("hours_updater_steam", SCRIPT)
updater = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater)


def reply(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    return response


class SteamRetryTest(unittest.TestCase):
    @patch.object(updater.time, "sleep")
    @patch.object(updater.requests, "get")
    def test_empty_response_is_retried(self, get, sleep):
        get.side_effect = [reply({"response": {}}),
                           reply({"response": {"games": [{"appid": 438100, "playtime_forever": 600}]}})]
        self.assertEqual(updater.get_playtime("id", "438100", "key"), 10.0)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(updater.STEAM_RETRY_DELAYS[0])

    @patch.object(updater.time, "sleep")
    @patch.object(updater.requests, "get")
    def test_missing_game_fails_without_retrying(self, get, sleep):
        get.return_value = reply({"response": {"games": [{"appid": 1, "playtime_forever": 5}]}})
        with self.assertRaises(SystemExit):
            updater.get_playtime("id", "438100", "key")
        self.assertEqual(get.call_count, 1)
        sleep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
