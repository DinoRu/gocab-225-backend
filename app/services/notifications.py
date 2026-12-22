"""Boîte de notifications du client (lecture, compteur, marquage comme lu)."""
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import NotFoundError
from app.models.notification import Notification

# Au-delà, les plus anciennes ne sont plus listées (elles restent en base).
KEEP_DAYS = 90


class NotificationService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    @staticmethod
    def _mine(user_id: UUID):
        return Notification.user_id == user_id

    async def list(self, user_id: UUID, *, unread_only: bool, page: int, limit: int) -> tuple[list[Notification], int]:
        where = [self._mine(user_id)]
        if unread_only:
            where.append(Notification.read_at.is_(None))
        total = await self.session.scalar(select(func.count()).select_from(Notification).where(*where)) or 0
        rows = await self.session.scalars(
            select(Notification).where(*where)
            .order_by(Notification.created_at.desc(), Notification.id.desc())
            .offset((page - 1) * limit).limit(limit)
        )
        return list(rows.all()), total

    async def unread_count(self, user_id: UUID) -> int:
        return await self.session.scalar(
            select(func.count()).select_from(Notification)
            .where(self._mine(user_id), Notification.read_at.is_(None))
        ) or 0

    async def mark_read(self, user_id: UUID, notification_id: UUID) -> Notification:
        row = await self.session.get(Notification, notification_id)
        if row is None or row.user_id != user_id:
            raise NotFoundError("Notification introuvable.")
        if row.read_at is None:
            row.read_at = datetime.now(timezone.utc)
            await self.session.commit()
            await self.session.refresh(row)
        return row

    async def mark_all_read(self, user_id: UUID) -> int:
        res = await self.session.execute(
            update(Notification)
            .where(self._mine(user_id), Notification.read_at.is_(None))
            .values(read_at=datetime.now(timezone.utc))
        )
        await self.session.commit()
        return res.rowcount or 0
