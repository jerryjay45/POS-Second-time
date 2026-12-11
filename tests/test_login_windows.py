"""
The login window and the dashboards: a logged-out dashboard used to bring the login window back
over the NEXT person's session whenever Python happened to clean it up (the program seemed to open a
second copy of itself). One dashboard is open at a time, and only the current one may bring the
login screen back.

Run from the project folder:   python -m unittest tests.test_login_windows -v
"""
import gc
import os
import sys
import tempfile
import unittest

_TMP = tempfile.mkdtemp(prefix="pos_login_")
os.environ["MERCHANTPOS_HOME"] = _TMP
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.makedirs(os.path.join(_TMP, "data"), exist_ok=True)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtCore import QEvent                                          # noqa: E402
from PyQt6.QtWidgets import QApplication, QMainWindow                    # noqa: E402
_app = QApplication.instance() or QApplication([])

from core import init_all_databases                                      # noqa: E402
init_all_databases()
from core import db_users as U                                           # noqa: E402
from ui.login_window import LoginWindow                                  # noqa: E402
from ui.cashier.cashier_window import CashierWindow                      # noqa: E402

_n = [0]


def _user(role="cashier"):
    _n[0] += 1
    uid = U.add_user(f"Login {role} {_n[0]}", f"lg{role[:2]}{_n[0]}", "pass1234", role)
    return U.get_user_by_id(uid)


def _settle():
    """Let Qt and Python do their pending clean-up, as they will at some point while a till is in use."""
    for _ in range(2):
        _app.processEvents()
        _app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
    _app.processEvents()


def _dashboards(kind=QMainWindow):
    return [w for w in _app.topLevelWidgets() if isinstance(w, kind) and not isinstance(w, LoginWindow)]


def _others(before, kind=QMainWindow):
    """The dashboards that exist now and did not exist when the test began (other test files may
    leave windows of their own open in the same process)."""
    return [w for w in _dashboards(kind) if w not in before]


class OneDashboardAtATime(unittest.TestCase):
    def setUp(self):
        self.login = LoginWindow()
        self.login.show()
        _settle()
        self.before = _dashboards()

    def tearDown(self):
        if self.login._next is not None:
            self.login._release_current_window()
        self.login.close()
        _settle()

    def _log_in(self, user):
        self.login._on_login(user)
        _app.processEvents()

    def _log_out(self):
        w = self.login._next
        w.logout_requested.emit()           # what every Logout does ...
        w.force_close()                     # ... followed by closing the window
        _app.processEvents()

    def test_the_login_window_stays_away_while_someone_is_working(self):
        a, b = _user(), _user()
        self._log_in(a)
        self.assertFalse(self.login.isVisible())
        self._log_out()
        self.assertTrue(self.login.isVisible(), "after a logout the login screen is back")
        self._log_in(b)
        self.assertFalse(self.login.isVisible())
        _settle()                           # the moment the old window used to bring it back
        self.assertFalse(self.login.isVisible(), "the login window must not appear over a live session")
        self.assertTrue(self.login._next.isVisible())

    def test_many_logins_and_logouts_never_show_the_login_over_a_dashboard(self):
        users = [_user("cashier"), _user("supervisor"), _user("manager")]
        for i in range(9):
            self._log_in(users[i % 3])
            _settle()
            self.assertFalse(self.login.isVisible(), f"round {i}: login shown over a dashboard")
            self._log_out()
            self.assertTrue(self.login.isVisible())
            _settle()
            self.assertTrue(self.login.isVisible(), f"round {i}: login went away after a logout")

    def test_a_second_login_while_one_is_open_does_nothing(self):
        user = _user()
        self._log_in(user)
        first = self.login._next
        self._log_in(user)
        self._log_in(_user())
        self.assertIs(self.login._next, first)
        _settle()
        self.assertEqual(len(_others(self.before, CashierWindow)), 1)

    def test_a_logged_out_dashboard_is_deleted_not_left_behind(self):
        for _ in range(4):
            self._log_in(_user())
            self._log_out()
            _settle()
        self.assertEqual(_others(self.before, CashierWindow), [], "no hidden cashier windows pile up")
        self._log_in(_user())
        self.assertEqual(len(_others(self.before, CashierWindow)), 1)

    def test_if_the_open_dashboard_goes_away_unexpectedly_the_login_returns(self):
        self._log_in(_user())
        self.login._next.deleteLater()
        _settle()
        self.assertTrue(self.login.isVisible())
        self.assertIsNone(self.login._next)

    def test_an_old_window_going_away_late_cannot_bring_the_login_back(self):
        self._log_in(_user())
        old = self.login._next
        token_then = self.login._token
        self._log_out()
        self._log_in(_user())
        self.assertIsNot(self.login._token, token_then)
        self.login._on_window_destroyed(token_then)          # a late 'destroyed' from the old window
        self.assertFalse(self.login.isVisible())
        self.assertTrue(self.login._next.isVisible())

    def test_a_wrong_role_is_refused_without_opening_anything(self):
        self.login._on_login({"id": 1, "role": "alien", "full_name": "X"})
        self.assertEqual(_others(self.before), [])
        self.assertIsNone(self.login._next)


if __name__ == "__main__":
    unittest.main()
