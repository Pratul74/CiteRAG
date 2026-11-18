from alembic import command
from alembic.config import Config


def main() -> None:
    config = Config("alembic.ini")
    command.check(config)


if __name__ == "__main__":
    main()
