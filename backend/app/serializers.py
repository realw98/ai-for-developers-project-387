from app.generated.models import OwnerMeetingType
from app.models import MeetingType


def serialize_meeting_type(meeting_type: MeetingType) -> OwnerMeetingType:
    """Build the owner-facing representation of a meeting type."""
    return OwnerMeetingType(
        id=meeting_type.id,
        name=meeting_type.name,
        description=meeting_type.description,
        durationMinutes=meeting_type.duration_minutes,
        status=meeting_type.status,
    )
