"""Room and agent definitions. Each room is one small business line."""

RULES = (
    "Rules: write original work only. Never copy another seller's designs, titles or text. "
    "No trademarks, brand names or celebrity names. Be honest and accurate. "
    "You never post, publish, log in, create accounts, message anyone or handle money."
)

ROOMS = {
    "command": {
        "name": "Command Center", "agent": "Ultron", "role": "Manager",
        "worker": False,
    },
    "research": {
        "name": "Research Lab", "agent": "Nova", "role": "Trend researcher",
        "worker": True, "images": False,
        "task_hint": "find one underserved niche (print-on-demand theme, 2D game asset gap or affiliate blog topic)",
        "deliverable": (
            "A markdown note with: Niche name, Who buys it, Evidence from the sources, "
            "Why it is underserved, 5 original product or content angles."
        ),
    },
    "pod": {
        "name": "Factory 1: Print-on-Demand", "agent": "Forge", "role": "POD designer",
        "worker": True, "images": True,
        "task_hint": "one original print-on-demand design for a t-shirt or mug",
        "deliverable": (
            "A markdown listing with: Design brief (visual description), Title (max 80 chars), "
            "13 tags, Listing description (120-200 words). "
            "Also fill image_prompt with a short visual prompt for the design (no text in image)."
        ),
    },
    "services": {
        "name": "Factory 2: Services", "agent": "Atlas", "role": "Service designer",
        "worker": True, "images": False,
        "task_hint": "one honest freelance service offer (for example a YouTube thumbnail pack)",
        "deliverable": (
            "A markdown offer with: Title, What the buyer gets (exact count and formats), "
            "Delivery time, Revisions, What is NOT included, 3 package tiers with prices left as [PRICE]."
        ),
    },
    "content": {
        "name": "Factory 3: Content", "agent": "Quill", "role": "Blog writer",
        "worker": True, "images": False,
        "task_hint": "one helpful blog post draft with honest affiliate suggestions",
        "deliverable": (
            "A markdown blog draft (500-800 words) with a title, headings, and an affiliate "
            "disclosure line at the top starting 'Disclosure:'. Mark product suggestions as "
            "[AFFILIATE: product type] placeholders. No fake reviews or invented test results."
        ),
    },
    "assets": {
        "name": "Factory 4: Assets", "agent": "Pixel", "role": "Game asset designer",
        "worker": True, "images": True,
        "task_hint": "one 2D game asset pack idea",
        "deliverable": (
            "A markdown pack spec with: Pack name, Art style, List of 8-12 assets with sizes, "
            "Target game genre, Store description (100-150 words). "
            "Also fill image_prompt with a short prompt for one sample asset on a plain background."
        ),
    },
    "video": {
        "name": "Factory 5: Video", "agent": "Reel", "role": "Video producer",
        "worker": False,  # runs its own pipeline (see video.py), not the generic worker
    },
    "rnd": {
        "name": "Video R&D Lab", "agent": "Scout", "role": "Idea + performance analyst",
        "worker": False,
    },
    "ledger": {
        "name": "Ledger", "agent": None, "role": "Manual entries only",
        "worker": False,
    },
}

WORKER_ROOMS = [k for k, r in ROOMS.items() if r["worker"]]
