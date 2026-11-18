from __future__ import annotations

import asyncio

from core.config import settings
from services.retention import cleanup_expired_data


async def main() -> int:
    if settings.DATA_RETENTION_DAYS <= 0:
        print("Retention cleanup is disabled (DATA_RETENTION_DAYS=0).")
        return 0
    counts = await cleanup_expired_data()
    print(
        "Retention cleanup complete: "
        f"conversations={counts['conversations']} documents={counts['documents']} "
        f"chunks={counts['chunks']} citations={counts['citations']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
