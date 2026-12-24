# GLP-1 medicine date bugs

**Status:** reported, not fixed. Left for later on 23 December 2026.

Two screens can show or record a medicine-change date that is one day out. Both mix up
the user's local date with UTC (the world reference time). The Readmissions app is not
covered by this report.

| # | Screen | What goes wrong | Who is affected | Saves a wrong date? |
|---|---|---|---|---|
| 1 | Patient home | The change date shows one day early | Anyone west of UTC, including all of the US, at any time of day | No, display only |
| 2 | Medication card | The date box opens on the wrong day | US evenings; before 5 am in Pakistan | **Yes, if nobody corrects it** |

Fix number 2 first, because it can put a wrong date in the patient's record.

## 1. Patient home shows the date a day early

**Where:** `GLP1/Frontend/src/pages/PatientHome.jsx`, `formatDate` (line 27), used for the
medicine-change date (line 146).

**Example:** a change recorded for 20 December 2026.

| Patient is in | Shown |
|---|---|
| New York or Los Angeles | 19 December 2026 (wrong) |
| Pakistan | 20 December 2026 (right) |

**Cause:** the stored date has no time. The browser reads it as midnight UTC, which is
still the evening before in the US.

**Fix:** read a date that has no time as a local day. Dates that do have a time, such as
the last request date on line 226, stay as they are.

```js
return new Date(iso.length === 10 ? `${iso}T00:00:00` : iso).toLocaleDateString(/* unchanged */);
```

## 2. Medication card opens on the wrong day

**Where:** `GLP1/Frontend/src/components/medications/MedicationCard.jsx`, line 18. The value
fills the date box (line 57) and is also the latest date allowed (line 152).

**Examples,** on 23 December:

| Clinician is in | Local time | Date box opens on |
|---|---|---|
| New York or Los Angeles | 8 pm | 24 December (tomorrow) |
| Pakistan | 2 am | 22 December (yesterday), and the 23rd cannot be picked |

**Cause:** "today" is worked out in UTC, not in the clinician's time zone.

**Effect:** in the US example, a server running on UTC has already reached the 24th, so it
accepts the date and saves it. The patient then has a change dated tomorrow.

**Fix, in two parts that must go together:**

1. Use the local date in `MedicationCard.jsx`:

   ```js
   const today = new Date().toLocaleDateString('en-CA');   // local, YYYY-MM-DD
   ```

2. Allow one day of slack in `GLP1/Backend/core/medications.py` (line 149). Without it, a
   clinician whose date is ahead of the server's is refused with "Record a change once it
   has happened, not in advance":

   ```python
   if when > date.today() + timedelta(days=1):
   ```

   `timedelta` also has to be added to the `datetime` import. The trade-off is that the
   server would then accept a date one day ahead from anyone calling it directly. The date
   box itself still stops at today.

## Records already saved

Some saved changes may be a day out. They could be looked for by comparing
`effective_date` with `recorded_at`: a change dated after the clinician's local day is
suspect. This has not been checked, and changing live records needs approval first.

## How this was checked

- The code was read on 23 December 2026.
- The date results above were reproduced by running the same date code in the New York,
  Los Angeles, Pakistan and UTC time zones.
- The screens were not opened in a browser, and no live data was looked at.

## Tests to do with the fix

- Patient home shows the stored date in a US time zone and in Pakistan.
- The date box opens on the local day at 8 pm in New York and at 2 am in Pakistan.
- The server accepts today and one day ahead, and refuses two days ahead.
