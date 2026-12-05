// SPIRE Poultry Intelligence — registration endpoint
// Standalone Apps Script. Appends one row per registration to the sheet below.
// Deploy as Web app: Execute as = Me (owner), Access = Anyone (anonymous POSTs must work).

var SHEET_ID = '1lQD--vdz8DecHQK_TfHIc2vOppzRhFHZmDegq4pSceM';
var HEADERS = ['Timestamp', 'Name', 'Phone', 'Version'];

function doPost(e) {
  try {
    var data = JSON.parse(e.postData.contents || '{}');
    var name = String(data.name || '').trim();
    var phone = String(data.phone || '').trim();
    var version = String(data.version || '').trim();
    if (!name) return out({ ok: false, error: 'missing name' });
    if (!/^01[0-9]{9}$/.test(phone)) return out({ ok: false, error: 'invalid phone' });
    if (version !== 'full' && version !== 'demo') version = 'full';

    var ss = SpreadsheetApp.openById(SHEET_ID);
    ss.setSpreadsheetTimeZone('Africa/Cairo'); // timestamps display in Egypt time
    var sh = ss.getSheets()[0];
    if (sh.getLastRow() === 0) {
      sh.appendRow(HEADERS); // self-header: first ever call creates the header row
    }
    // No duplicate rows: the same phone + same version registers only once.
    // The user can still use the app from any device; only the extra row is skipped.
    var lastRow = sh.getLastRow();
    if (lastRow > 1) {
      var phones = sh.getRange(2, 3, lastRow - 1, 1).getValues();
      var versions = sh.getRange(2, 4, lastRow - 1, 1).getValues();
      for (var i = 0; i < phones.length; i++) {
        var p = String(phones[i][0]).replace(/^'/, '').trim();
        var v = String(versions[i][0]).trim();
        if (p === phone && v === version) return out({ ok: true, duplicate: true });
      }
    }
    // Timestamp as a Cairo-time string (yyyy-MM-dd HH:mm:ss) so it displays
    // exactly, whatever the sheet's timezone. Phone prefixed with an apostrophe
    // so Sheets keeps it as text and the leading zero survives (010...).
    var ts = Utilities.formatDate(new Date(), 'Africa/Cairo', 'yyyy-MM-dd HH:mm:ss');
    sh.appendRow([ts, name, "'" + phone, version]);
    return out({ ok: true });
  } catch (err) {
    return out({ ok: false, error: String(err) });
  }
}

function doGet() {
  return out({ ok: true, service: 'spire-registration' });
}

function out(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}
