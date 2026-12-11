# Indian Council for the Roast Room

Eight new seats, each an AI agent built from that person's public interviews, talks and posts. They are agents reasoning from public material, not the real people. Every quote in a brain is verbatim and carries a source id. Everything else is the agent's own reasoning.

| Key | Agent | Pillar | The question they own |
|---|---|---|---|
| `kamath` | Nithin Kamath | Bootstrapping, risk, and staying profitable | Can you survive this without outside money, and what kills you if you are wrong? |
| `vembu` | Sridhar Vembu | Long-term building, R&D, and independence | Are you building something that lasts, or something to sell? |
| `kunal` | Kunal Shah | Consumer psychology and trust | Is this so much better that people change their behaviour, and will they trust you with it? |
| `murthy` | Narayana Murthy | Values, governance, and discipline | Would you be proud of how this gets done, and do the facts support it? |
| `nayar` | Falguni Nayar | Brand trust, retail and online together | Does the customer trust you enough to come back, and can you get there profitably? |
| `bansal` | Peyush Bansal | Customer obsession and omnichannel scale | Will existing customers come back and bring others, wherever they shop? |
| `mittal` | Anupam Mittal | Investor lens: market size, valuation, and founder judgment | Is this a big enough business to be worth your life, and would a sane investor back it at your price? |
| `aman` | Aman Gupta | D2C marketing, distribution, and frugal brand building | How do you sell this, to whom, and at what cost? |

These eight are the **default board**, and `roster.json` has `"region": "india"`. With that setting, the Chair recommends seats only from this board. The original 12 advisors are still there; name them with `--seats` to use them.

## Install

1. Unzip this into your `roast-room` clone, at the top level. It adds or overwrites only these files:
   - `.claude/agents/council-{kamath,vembu,kunal,murthy,nayar,bansal,mittal,aman}.md`
   - `.claude/skills/roast-room/brains/<8 new folders>/`
   - `.claude/skills/roast-room/roster.json`, `references/seats.md`, `SKILL.md`
   - this file
2. Restart Claude Code so the new agents load.

## Run it

```
npm start                      # the room, at http://localhost:4730
claude
/roast-room <your decision, options, numbers, limits, and which way you lean>
/roast-room ask kamath Should I raise a seed round or keep bootstrapping?
/roast-room --quick ...        # four seats, cheaper
/roast-room --seats kamath,kunal,aman,mittal ...
```

## Brains: starter and deepened

Sridhar Vembu's brain has been deepened with `/newroaster`: 78 sources (51 web, 27 video). The other seven are **starter brains**, with 8 to 12 sourced excerpts each. Each starter brain folder has a `urls.txt` listing its sources.

To deepen another seat, run this on your own machine:

```
/newroaster Nithin Kamath
```

When it says the seat already exists, choose refresh. Ask it to keep `.claude/agents/council-<key>.md` as it is, so the quoting and third-person rules stay.

## Portraits (free, local)

No portraits are included. To make them:

1. Put one clear photo per person in `photos/<key>.png`, for example `photos/kamath.png`. Use photos you have the right to use, and credit the photographer where the licence asks.
2. Run `pip install opencv-python numpy mediapipe`.
3. Run `python scripts/cartoonify.py`. Add seat keys to make only those, for example `python scripts/cartoonify.py kunal mittal`.

The script makes `<key>-base`, `-open`, `-mid` and `-blink` frames in `app/public/portraits/`. A seat without a photo shows a coloured bust with its initials. `photos/` and the generated portraits are ignored by git.

## Voices and Hindi

- **Voice on / off:** a button next to the speed controls. Each advisor gets a distinct built-in browser voice (Indian English, or Hindi for Hindi lines). These are generic voices; none is meant to sound like the real person.
- **Mic and reply language:** the decision box has a mic for voice typing in Hindi or English, plus **Reply in: English / Hindi**. These show only when the room runs councils itself (`COUNCIL_RUNNER=api` and an Anthropic API key in `.env`, billed separately).
- Use Chrome or Edge.
