"""Official OpenReview invitations used by supported peer-reviewed research tracks."""

REVIEW_VENUES = {"iclr": "ICLR.cc", "icml": "ICML.cc", "neurips": "NeurIPS.cc"}
NEURIPS_TRACKS = {
    2025: {"Conference": "Main Conference Track", "Datasets_and_Benchmarks_Track": "Datasets and Benchmarks Track",
           "Position_Paper_Track": "Position Paper Track", "Creative_AI_Track": "Creative AI Track"},
    2026: {"Conference": "Main Conference Track", "Evaluations_and_Datasets_Track": "Evaluations and Datasets Track",
           "Position_Paper_Track": "Position Paper Track", "Creative_AI_Track": "Creative AI Track"},
}


def review_tracks(venue, year):
    if venue == "neurips" and year in NEURIPS_TRACKS:
        return tuple(NEURIPS_TRACKS[year])
    if venue == "icml":
        return ("Conference", "Position_Paper_Track")
    return ("Conference",)


def paper_review_track(venue, year, paper):
    """Resolve the invitation from the local program's track, independent of the decision."""
    if paper.get("status") == "Journal Presentation":
        return None
    label = paper.get("program_type")
    if not label:
        return "Conference"
    if venue == "neurips":
        return next((track for track, name in NEURIPS_TRACKS.get(year, {}).items() if name == label), None)
    if venue == "icml" and label in ("Position Paper", "Position Paper Track"):
        return "Position_Paper_Track"
    return "Conference"
