import "@typespec/http";
import "@typespec/openapi3";

using TypeSpec.Http;
using TypeSpec.OpenAPI;

@service(#{
    title: "Calendar App API"
})
@server("/api", "Calendar API")
namespace CalendarAPI;

model HealthResponse {
  status: "ok";
}

enum MeetingTypeStatus {
  active: "active",
  removed: "removed",
}

union MeetingDurationMinutes {
  Fifteen: 15;
  Thirty: 30;
  FortyFive: 45;
  Sixty: 60;
  SeventyFive: 75;
  Ninety: 90;
  OneHundredFive: 105;
  OneHundredTwenty: 120;
  OneHundredThirtyFive: 135;
  OneHundredFifty: 150;
  OneHundredSixtyFive: 165;
  OneHundredEighty: 180;
  OneHundredNinetyFive: 195;
  TwoHundredTen: 210;
  TwoHundredTwentyFive: 225;
  TwoHundredForty: 240;
}

model PublicMeetingType {
  @minValue(1)
  id: int32;

  /** Leading and trailing whitespace is trimmed before validation. */
  @minLength(1)
  @maxLength(120)
  name: string;

  @minLength(1)
  @maxLength(2000)
  description: string;

  durationMinutes: MeetingDurationMinutes;
}

model OwnerMeetingType {
  @minValue(1)
  id: int32;

  /** Leading and trailing whitespace is trimmed before validation. */
  @minLength(1)
  @maxLength(120)
  name: string;

  @minLength(1)
  @maxLength(2000)
  description: string;

  durationMinutes: MeetingDurationMinutes;
  status: MeetingTypeStatus;
}

model CreateMeetingTypeRequest {
  /**
   * Input is trimmed before validation.
   * Active names are unique case-insensitively after trimming. Removed names may be reused.
   */
  @minLength(1)
  @maxLength(120)
  name: string;

  /** Input is trimmed before validation. */
  @minLength(1)
  @maxLength(2000)
  description: string;

  durationMinutes: MeetingDurationMinutes;
}

model FieldError {
  field: string;
  message: string;
}

@error
model MeetingTypeValidationError {
  code: "VALIDATION_ERROR";
  /** Human-readable Russian message. */
  message: string;
  fieldErrors?: FieldError[];
}

@error
model DuplicateMeetingTypeNameError {
  code: "DUPLICATE_MEETING_TYPE_NAME";
  /** Human-readable Russian message. */
  message: string;
}

@error
model MeetingTypeNotFoundError {
  code: "MEETING_TYPE_NOT_FOUND";
  /** Human-readable Russian message. */
  message: string;
}

model BookingWindow {
  /** IANA timezone identifier used by the owner's calendar. */
  timeZone: string;

  /** Tomorrow in the owner's timezone. */
  startDate: plainDate;

  /** The date 14 calendar days after today, inclusive, in the owner's timezone. */
  endDate: plainDate;

  /** Monday through Friday in the booking window, regardless of slot availability. */
  selectableDates: plainDate[];
}

model AvailableSlot {
  /** RFC 3339 timestamp with the owner's local UTC offset. */
  start: offsetDateTime;

  /** RFC 3339 timestamp with the owner's local UTC offset. */
  end: offsetDateTime;
}

model MeetingTypeAvailability {
  /** Calendar date in the owner's timezone. */
  date: plainDate;

  /** IANA timezone identifier used by the owner's calendar. */
  timeZone: string;

  /** Sorted by start time; empty when no slots are available on this date. */
  slots: AvailableSlot[];
}

model CreateBookingRequest {
  @minValue(1)
  meetingTypeId: int32;

  /** Exact offset timestamp returned by the availability endpoint. */
  start: offsetDateTime;

  /** Input is trimmed before validation. */
  @minLength(1)
  @maxLength(120)
  guestName: string;

  /**
   * Input is trimmed before validation; the original casing is preserved.
   * The same email address may be used for multiple bookings.
   */
  @minLength(1)
  @maxLength(254)
  @format("email")
  guestEmail: string;
}

model BookingConfirmation {
  @minValue(1)
  id: int32;

  @minLength(1)
  @maxLength(120)
  meetingTypeName: string;

  start: offsetDateTime;
  end: offsetDateTime;

  /** IANA timezone identifier used by the owner's calendar. */
  timeZone: string;
}

model OwnerBooking {
  @minValue(1)
  id: int32;

  @minLength(1)
  @maxLength(120)
  guestName: string;

  @minLength(1)
  @maxLength(254)
  @format("email")
  guestEmail: string;

  @minValue(1)
  meetingTypeId: int32;

  @minLength(1)
  @maxLength(120)
  meetingTypeName: string;

  meetingTypeStatus: MeetingTypeStatus;
  start: offsetDateTime;
  end: offsetDateTime;

  /** IANA timezone identifier used by the owner's calendar. */
  timeZone: string;
}

model OwnerBookings {
  /** Upcoming bookings matching the active filters, sorted by start time. */
  bookings: OwnerBooking[];

  /**
   * Meeting types with at least one upcoming booking, removed ones included,
   * sorted by name. Built before filtering, so the active filters never
   * change the options.
   */
  meetingTypes: OwnerMeetingType[];
}

@error
model BookingConflictError {
  code: "SLOT_UNAVAILABLE";
  /** Human-readable Russian message. */
  message: string;
}

@error
model BookingTemporarilyUnavailableError {
  code: "BOOKING_TEMPORARILY_UNAVAILABLE";
  /** Human-readable Russian message. */
  message: string;
}

@route("/health")
@summary("Health check")
@get
op health(): HealthResponse;

@route("/booking-window")
@summary("Get the booking window and selectable weekdays")
@get
op getBookingWindow(): BookingWindow;

@route("/meeting-types")
@summary("List active meeting types alphabetically for guests")
@get
op listPublicMeetingTypes(): {
  @statusCode statusCode: 200;
  @body meetingTypes: PublicMeetingType[];
};

@route("/owner/meeting-types")
@summary("List all active and removed meeting types for the owner, newest first")
@get
op listOwnerMeetingTypes(): {
  @statusCode statusCode: 200;
  @body meetingTypes: OwnerMeetingType[];
};

@route("/owner/meeting-types")
@summary("Create a meeting type")
@post
op createMeetingType(@body request: CreateMeetingTypeRequest):
  | {
      @statusCode statusCode: 201;
      @body meetingType: OwnerMeetingType;
    }
  | {
      @statusCode statusCode: 400;
      @body error: MeetingTypeValidationError;
    }
  | {
      @statusCode statusCode: 409;
      @body error: DuplicateMeetingTypeNameError;
    };

/** Existing meetings remain valid, and repeating this request succeeds. */
@route("/owner/meeting-types/{id}")
@summary("Irreversibly remove a meeting type from the public catalog")
@delete
op removeMeetingType(@path @minValue(1) id: int32):
  | {
      @statusCode statusCode: 204;
    }
  | {
      @statusCode statusCode: 404;
      @body error: MeetingTypeNotFoundError;
    };

/** Revalidates availability and derives the booking end from the meeting type. */
@route("/bookings")
@summary("Create a booking")
@post
op createBooking(@body request: CreateBookingRequest):
  | {
      @statusCode statusCode: 201;
      @body booking: BookingConfirmation;
    }
  | {
      @statusCode statusCode: 400;
      @body error: MeetingTypeValidationError;
    }
  | {
      @statusCode statusCode: 404;
      @body error: MeetingTypeNotFoundError;
    }
  | {
      @statusCode statusCode: 409;
      @body error: BookingConflictError;
    }
  | {
      @statusCode statusCode: 503;
      @body error: BookingTemporarilyUnavailableError;
    };

/** Excludes meetings whose start time is before now; bookings are sorted by start time, and the type options cover all upcoming bookings before filtering. */
@route("/owner/bookings")
@summary("List upcoming bookings across all meeting types")
@get
op listOwnerBookings(
  /**
   * Partial, case-insensitive match against the guest display name, never the email.
   * Surrounding whitespace is trimmed; a value that is empty after trimming keeps every upcoming booking.
   */
  @query guestName?: string,
  /**
   * Keeps only upcoming bookings of the meeting type with this ID; combined
   * with ``guestName`` both filters must match. An unknown ID yields no
   * bookings; a blank value keeps every upcoming booking; a value that is
   * not a positive integer is rejected with a validation error.
   */
  @query @minValue(1) meetingTypeId?: int32,
):
  | {
      @statusCode statusCode: 200;
      @body bookings: OwnerBookings;
    }
  | {
      @statusCode statusCode: 400;
      @body error: MeetingTypeValidationError;
    };

/** Slots exclude overlaps with existing meetings of any type. */
@route("/meeting-types/{id}/availability")
@summary("List available slots for a selected date")
@get
op getMeetingTypeAvailability(
  @path @minValue(1) id: int32,
  /** Date in the owner's timezone; it must fall inside the booking window. */
  @query date: plainDate,
):
  | {
      @statusCode statusCode: 200;
      @body availability: MeetingTypeAvailability;
    }
  | {
      @statusCode statusCode: 400;
      @body error: MeetingTypeValidationError;
    }
  | {
      @statusCode statusCode: 404;
      @body error: MeetingTypeNotFoundError;
    };
