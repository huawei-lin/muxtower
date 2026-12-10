from datetime import datetime

from pydantic import BaseModel, Field

MIN_USES = 2  # a command is suggested once it was sent this many times
MAX_ARGUMENT = 100  # characters of an argument kept with its command; a longer one is not kept
MAX_COMMAND = 64  # characters of the command word; a longer one is not a command kept
MAX_PER_RUNTIME = 200  # commands kept per runtime: the least used, then the oldest, go first


class SlashCommand(BaseModel):
    runtime: str = Field(description="the runtime id of the sessions it was sent to (`Session.runtime`)")
    command: str = Field(description='the word after the slash: "compact" for /compact')
    text: str = Field(
        description='what to offer, the slash included: "/model opus" once that full text was sent twice in a row '
        "(among its sends with an argument), else the command alone"
    )
    uses: int = Field(description="how many times the owner sent it to sessions of this runtime")
    last_used: datetime


class SlashCommands(BaseModel):
    commands: list[SlashCommand] = Field(
        description=f"used at least {MIN_USES} times, the most used first, then the latest used"
    )
