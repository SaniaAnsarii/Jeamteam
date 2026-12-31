"""
messages.py
The public announcement texts posted by /startvote and /endvote.
Change the wording here; the bot only fills in the blanks.

Custom emoji such as <a:cheering:1559742355320610927> only render if the bot
can see that emoji: it must be in the server that owns it, and in other
servers it needs the "Use External Emojis" permission.
"""

PLACE_MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def start_announcement(days: int | None = None) -> str:
    """Posted by /startvote right before the voting list. `days` fills in the
    "ends in N DAYS" line; if it's None that line is left out."""
    deadline = ""
    if days:
        unit = "DAY" if days == 1 else "DAYS"
        deadline = f"The festival ends in just {days} {unit}!\n\n"

    return (
        "Hello @everyone , NEW DESIGN FESTIVAL IS HERE! "
        "<a:cheering:1559742355320610927> <a:peepoSantarun:1574418411906400358>\n\n"
        "For all the new peeps:\n\n"
        "Check out all the designs and take your time deciding which ones you like. "
        "Once you've picked your favourites, head over to the voting list and cast your votes "
        "<:notes:1012766175970725938> <:notes:1012766175970725938> <:notes:1012766175970725938>\n\n"
        "Want to double-check a design before voting? No worries! You can go back to that "
        "particular design directly from the voting list and vote for your favourite. "
        "<:peepoCutePig:1558864314717184081> <:PepeHmm:1537075437308485752>\n\n"
        "A big thank you to everyone who submitted their amazing designs! ❤️ "
        "Now it's your turn to show some love and vote for your favourites.\n\n"
        f"{deadline}"
        "So what are you waiting for? VOTE VOTE VOTE VOTE!! CHOP CHOP!! "
        "<a:aPepedrunkrun:1576624825823137892> <a:EA_Pepe_PantsRun:1575527689668788376>"
    )


def podium(results: list[dict]) -> list[tuple[int, dict, int]]:
    """Picks the winners out of db.get_results() output (sorted, highest first).
    Returns [(place, design, points)] for places 1-3. Designs tied on points
    share a place (so two designs can both be 1st), and designs with 0 points
    never place."""
    winners = []
    for r in results:
        if r["points"] <= 0:
            continue
        place = 1 + sum(1 for other in results if other["points"] > r["points"])
        if place <= 3:
            winners.append((place, r["design"], r["points"]))
    return winners


def end_announcement(winners: list[tuple[int, dict, int]]) -> str:
    """Posted by /endvote. `winners` comes from podium(). The winners'
    submitters are @mentioned, which is the reveal of who made them."""
    header = (
        "VOTING IS NOW CLOSED! "
        "<a:cheering:1559742355320610927> <a:peepoSantarun:1574418411906400358>\n\n"
    )

    if not winners:
        return header + (
            "No votes were cast this time, so there's no winner. "
            "Thank you to everyone who took part! ❤️"
        )

    lines = []
    for place, design, _points in winners:
        who = f" — <@{design['submitter_id']}>" if design.get("submitter_id") else ""
        lines.append(f"{PLACE_MEDALS[place]} **Design {design['number']}**{who}")

    text = (
        header
        + "Thank you so much to everyone who voted, and to everyone who shared their "
        "amazing designs! ❤️\n\n"
        "And the winners of this Design Festival are...\n\n"
        + "\n".join(lines)
        + "\n\nCONGRATULATIONS! <a:cheering:1559742355320610927> "
        "The full results are coming up next, stay tuned! "
        "<:notes:1012766175970725938>"
    )
    return text[:2000]  # Discord's message limit
