"""Money formatting. All amounts are integer paise (D10)."""


def format_inr(paise: int) -> str:
    """Indian digit grouping, whole rupees: 4547200 -> '₹45,472'; 12345600 -> '₹1,23,456'."""
    if paise % 100:
        raise ValueError("display amounts must be whole rupees")
    rupees = paise // 100
    sign = "-" if rupees < 0 else ""
    s = str(abs(rupees))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"₹{sign}{s}"
