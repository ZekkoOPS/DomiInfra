import asyncio


async def seed() -> None:
    """Inventory is never seeded: every target must be explicitly enrolled."""
    return None


if __name__ == "__main__":
    asyncio.run(seed())
