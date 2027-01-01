"""Keys that run out by themselves are renewed long before that, so that nobody has to think of them."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from . import clock
from .db import Database
from .events import Bus
from .platforms import DRIVERS
from .platforms.base import Driver, DriverError
from .vault import Vault

LOG = logging.getLogger("castwerk")
SINCE = "token_at"  # beside the key itself: since when it is this one
EVERY, AGAIN = timedelta(days=7), timedelta(days=1)


def stamped(driver: Driver, entered: dict) -> dict:
    """What somebody has entered, and since when it counts."""
    return {**entered, SINCE: clock.iso(clock.now())} if driver.renew and entered.get("token") else entered


class Renewal:
    def __init__(self, db: Database, bus: Bus, vault: Vault) -> None:
        self.db, self.bus, self.vault = db, bus, vault
        self._tried: dict[int, datetime] = {}  # account -> when it was last tried in vain

    async def sweep(self) -> None:
        now = clock.now()
        for account in self.db.all("SELECT * FROM accounts WHERE secrets<>''"):
            driver, tried = DRIVERS.get(account["platform"]), self._tried.get(account["id"])
            if not driver or not driver.renew or tried and now - tried < AGAIN:
                continue
            try:
                held = self.vault.open(account["secrets"])
            except ValueError:
                continue
            if not held.get("token") or held.get(SINCE, "") > clock.iso(now - EVERY):
                continue
            self._tried[account["id"]] = now
            try:
                token = await driver.renew(held)
            except DriverError as error:
                LOG.warning("the key of account %s could not be renewed: %s", account["id"], error)
                if not error.retry:
                    self._say(account["id"], str(error))
                continue
            row = self.db.one("SELECT secrets FROM accounts WHERE id=?", account["id"])
            if row and row["secrets"] == account["secrets"]:  # else somebody has entered another one meanwhile
                self.db.update("accounts", account["id"], secrets=self.vault.seal({**held, "token": token, SINCE: clock.iso(clock.now())}))
                del self._tried[account["id"]]

    def _say(self, account_id: int, message: str) -> None:
        if self.db.run("UPDATE accounts SET status_note=? WHERE id=? AND status_note<>?", message, account_id, message):
            self.bus.send("accounts")
