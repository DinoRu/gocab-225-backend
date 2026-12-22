"""messagerie : une seule conversation par client (les messages portent la commande concernée)

Les fils existants d'un même client sont fusionnés dans le plus ancien :
- chaque message garde sa commande (order_id du fil de commande d'origine) ;
- le sujet d'un fil général sans pièce jointe est repris en tête de son premier message ;
- les dates de lecture sont recalculées pour ne perdre aucun non-lu.

Revision ID: p3f9b4a67c35
Revises: o2e8a3f56b24
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "p3f9b4a67c35"
down_revision: Union[str, Sequence[str], None] = "o2e8a3f56b24"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # 1. Les messages d'un fil de commande portent la commande.
    bind.execute(sa.text("""
        UPDATE conversation_messages m SET order_id = c.order_id
        FROM conversations c
        WHERE m.conversation_id = c.id AND c.order_id IS NOT NULL AND m.order_id IS NULL
    """))
    # 2. Sujet d'un fil général (sans pièce jointe au 1er message) repris en tête de ce message.
    bind.execute(sa.text("""
        UPDATE conversation_messages m SET body = c.subject || E'\n\n' || m.body
        FROM conversations c
        WHERE m.conversation_id = c.id AND c.order_id IS NULL AND m.item_id IS NULL
          AND m.id = (SELECT m2.id FROM conversation_messages m2 WHERE m2.conversation_id = c.id
                      ORDER BY m2.created_at, m2.id LIMIT 1)
          AND position(lower(c.subject) in lower(m.body)) <> 1
    """))
    # 3. Dates de lecture : juste avant le premier non-lu de chaque côté, sinon la plus récente.
    rows = bind.execute(sa.text("""
        SELECT c.client_id,
          (SELECT min(c0.created_at) FROM conversations c0 WHERE c0.client_id = c.client_id) AS first_created,
          min(CASE WHEN EXISTS (SELECT 1 FROM conversation_messages m WHERE m.conversation_id = c.id
                AND m.sender_role = 'admin' AND m.created_at > coalesce(c.client_last_read_at, 'epoch'))
              THEN (SELECT min(m.created_at) FROM conversation_messages m WHERE m.conversation_id = c.id
                AND m.sender_role = 'admin' AND m.created_at > coalesce(c.client_last_read_at, 'epoch')) END) AS client_unread,
          max(c.client_last_read_at) AS client_read,
          min(CASE WHEN EXISTS (SELECT 1 FROM conversation_messages m WHERE m.conversation_id = c.id
                AND m.sender_role = 'client' AND m.created_at > coalesce(c.admin_last_read_at, 'epoch'))
              THEN (SELECT min(m.created_at) FROM conversation_messages m WHERE m.conversation_id = c.id
                AND m.sender_role = 'client' AND m.created_at > coalesce(c.admin_last_read_at, 'epoch')) END) AS admin_unread,
          max(c.admin_last_read_at) AS admin_read,
          max(c.last_message_at) AS last_at
        FROM conversations c GROUP BY c.client_id
    """)).mappings().all()
    for r in rows:
        keep = bind.execute(sa.text(
            "SELECT id FROM conversations WHERE client_id = :c ORDER BY created_at, id LIMIT 1"
        ), {"c": r["client_id"]}).scalar()
        bind.execute(sa.text("""
            UPDATE conversation_messages SET conversation_id = :keep
            WHERE conversation_id IN (SELECT id FROM conversations WHERE client_id = :c AND id <> :keep)
        """), {"keep": keep, "c": r["client_id"]})
        bind.execute(sa.text("DELETE FROM conversations WHERE client_id = :c AND id <> :keep"),
                     {"keep": keep, "c": r["client_id"]})
        bind.execute(sa.text("""
            UPDATE conversations SET
              subject = 'Service client',
              last_message_at = :last_at,
              client_last_read_at = CASE WHEN CAST(:cu AS timestamp) IS NOT NULL
                  THEN CAST(:cu AS timestamp) - interval '1 microsecond' ELSE CAST(:cr AS timestamp) END,
              admin_last_read_at = CASE WHEN CAST(:au AS timestamp) IS NOT NULL
                  THEN CAST(:au AS timestamp) - interval '1 microsecond' ELSE CAST(:ar AS timestamp) END
            WHERE id = :keep
        """), {"keep": keep, "last_at": r["last_at"], "cu": r["client_unread"], "cr": r["client_read"],
               "au": r["admin_unread"], "ar": r["admin_read"]})

    op.drop_constraint("uq_conversations_order", "conversations", type_="unique")
    op.drop_column("conversations", "order_id")
    op.create_unique_constraint("uq_conversations_client", "conversations", ["client_id"])


def downgrade() -> None:
    # Les fils fusionnés ne sont pas recréés : on rétablit seulement le schéma.
    op.drop_constraint("uq_conversations_client", "conversations", type_="unique")
    op.add_column("conversations", sa.Column(
        "order_id", sa.UUID(), sa.ForeignKey("catalogue_orders.id", ondelete="CASCADE"), nullable=True,
    ))
    op.create_unique_constraint("uq_conversations_order", "conversations", ["order_id"])
