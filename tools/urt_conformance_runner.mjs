#!/usr/bin/env node
/**
 * Independent zero-dependency Node.js ES module conformance runner for URT v1.
 *
 * Uses only Node core built-ins (node:fs, node:crypto, node:process).
 * Reads explicit manifest (urt.conformance-suite/v1) and explicit pinned TZif
 * bundle (urt.tzif-bundle/v1). Never consults host TZ/TZPATH, Intl timezone
 * databases, SQLite, Autodo, or network endpoints.
 */
import crypto from "node:crypto";
import fs from "node:fs";
import process from "node:process";

const CONFORMANCE_REPORT_SCHEMA = "urt.conformance-report/v1";
const TZIF_BUNDLE_SCHEMA = "urt.tzif-bundle/v1";
const CONFORMANCE_SUITE_SCHEMA = "urt.conformance-suite/v1";
const MAX_JSON_BYTES = 1_048_576;
const MAX_DESCRIPTOR_BYTES = 65_536;
const MAX_URI_LENGTH = 90_000;
const MAX_DURATION_SECONDS = 315_576_000n;
const MAX_SAFE_INT_BIG = 9007199254740991n;
const WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"];
const SCHEDULE_KEYS = new Set(["urt", "kind", "dtstart", "tzid", "tzdb", "rrule", "exdates"]);
const RULE_KEYS = new Set(["FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "WKST", "COUNT", "UNTIL"]);

// Proleptic Gregorian year bounds [0001-01-01T00:00:00.000000Z, 9999-12-31T23:59:59.999999Z]
const MIN_DAYS = daysFromCivil(1, 1, 1);
const MAX_DAYS = daysFromCivil(9999, 12, 31);
const MIN_EPOCH_US = MIN_DAYS * 86_400_000_000n;
const MAX_EPOCH_US = (MAX_DAYS + 1n) * 86_400_000_000n - 1n;

class URTError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function sha256Hex(bufOrStr) {
  return crypto.createHash("sha256").update(bufOrStr).digest("hex");
}

function floorDivBig(a, b) {
  if (b <= 0n) throw new RangeError("divisor must be positive");
  return a >= 0n ? a / b : -((-a + b - 1n) / b);
}

function floorDivInt(a, b) {
  return Math.floor(a / b);
}

function isLeapYear(y) {
  return y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
}

function daysInMonth(y, m) {
  if (m === 2) return isLeapYear(y) ? 29 : 28;
  return [0, 31, 0, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][m];
}

function weekdayMon0(ordinalDays) {
  // 1970-01-01 was Thursday (3 in Mon=0..Sun=6)
  const mod = Number(((ordinalDays + 3n) % 7n + 7n) % 7n);
  return mod;
}

// Howard Hinnant civil-from-days / days-from-civil with epoch 1970-01-01 = 0
function daysFromCivil(y, m, d) {
  let yy = BigInt(y) - (m <= 2 ? 1n : 0n);
  const era = floorDivBig(yy, 400n);
  const yoe = yy - era * 400n;
  const doy = (153n * BigInt(m + (m > 2 ? -3 : 9)) + 2n) / 5n + BigInt(d) - 1n;
  const doe = yoe * 365n + yoe / 4n - yoe / 100n + doy;
  return era * 146097n + doe - 719468n;
}

function civilFromDays(z) {
  const zz = z + 719468n;
  const era = floorDivBig(zz, 146097n);
  const doe = zz - era * 146097n;
  const yoe = (doe - doe / 1460n + doe / 36524n - doe / 146096n) / 365n;
  let y = yoe + era * 400n;
  const doy = doe - (365n * yoe + yoe / 4n - yoe / 100n);
  const mp = (5n * doy + 2n) / 153n;
  const d = doy - (153n * mp + 2n) / 5n + 1n;
  const m = mp + (mp < 10n ? 3n : -9n);
  y += m <= 2n ? 1n : 0n;
  return { y: Number(y), m: Number(m), d: Number(d) };
}

// Strict UTF-8 + RFC 8259 parser preserving lexical floats and rejecting duplicate keys / lone surrogates
function parseStrictJson(rawInput) {
  let text;
  if (Buffer.isBuffer(rawInput) || rawInput instanceof Uint8Array) {
    if (rawInput.byteLength > MAX_JSON_BYTES) {
      throw new URTError("input_limit", "JSON exceeds 1 MiB");
    }
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(rawInput);
    } catch {
      throw new URTError("invalid_json", "Expected UTF-8");
    }
  } else if (typeof rawInput === "string") {
    const byteLen = Buffer.byteLength(rawInput, "utf8");
    if (byteLen > MAX_JSON_BYTES) {
      throw new URTError("input_limit", "JSON exceeds 1 MiB");
    }
    for (let i = 0; i < rawInput.length; i++) {
      const code = rawInput.charCodeAt(i);
      if (code >= 0xd800 && code <= 0xdbff) {
        const next = rawInput.charCodeAt(i + 1);
        if (!(next >= 0xdc00 && next <= 0xdfff)) {
          throw new URTError("invalid_json", "Invalid Unicode scalar value");
        }
        i++;
      } else if (code >= 0xdc00 && code <= 0xdfff) {
        throw new URTError("invalid_json", "Invalid Unicode scalar value");
      }
    }
    text = rawInput;
  } else {
    throw new URTError("input_limit", "Expected text or bytes");
  }

  let pos = 0;
  const n = text.length;
  const lexicalFloats = new Set();

  function skipWs() {
    while (pos < n) {
      const c = text.charCodeAt(pos);
      if (c === 0x20 || c === 0x09 || c === 0x0a || c === 0x0d) pos++;
      else break;
    }
  }

  function parseString() {
    pos++; // consume opening '"'
    let out = "";
    while (pos < n) {
      const c = text.charCodeAt(pos++);
      if (c === 0x22) return out;
      if (c < 0x20) throw new URTError("invalid_json", "Unescaped control character in JSON string");
      if (c === 0x5c) {
        if (pos >= n) throw new URTError("invalid_json", "Unterminated escape sequence");
        const esc = text.charCodeAt(pos++);
        switch (esc) {
          case 0x22: out += '"'; break;
          case 0x5c: out += "\\"; break;
          case 0x2f: out += "/"; break;
          case 0x62: out += "\b"; break;
          case 0x66: out += "\f"; break;
          case 0x6e: out += "\n"; break;
          case 0x72: out += "\r"; break;
          case 0x74: out += "\t"; break;
          case 0x75: {
            const hex = text.slice(pos, pos + 4);
            if (!/^[0-9A-Fa-f]{4}$/.test(hex)) {
              throw new URTError("invalid_json", "Invalid \\u escape");
            }
            pos += 4;
            const unit = parseInt(hex, 16);
            if (unit >= 0xd800 && unit <= 0xdbff) {
              if (text.slice(pos, pos + 2) !== "\\u") {
                throw new URTError("invalid_canonical_json", "Lone UTF-16 high surrogate");
              }
              const lowHex = text.slice(pos + 2, pos + 6);
              if (!/^[0-9A-Fa-f]{4}$/.test(lowHex)) {
                throw new URTError("invalid_json", "Invalid low surrogate escape");
              }
              const low = parseInt(lowHex, 16);
              if (low < 0xdc00 || low > 0xdfff) {
                throw new URTError("invalid_canonical_json", "High surrogate not followed by low surrogate");
              }
              pos += 6;
              out += String.fromCharCode(unit, low);
            } else if (unit >= 0xdc00 && unit <= 0xdfff) {
              throw new URTError("invalid_canonical_json", "Lone UTF-16 low surrogate");
            } else {
              out += String.fromCharCode(unit);
            }
            break;
          }
          default:
            throw new URTError("invalid_json", "Invalid escape character");
        }
      } else {
        out += String.fromCharCode(c);
      }
    }
    throw new URTError("invalid_json", "Unterminated string");
  }

  function parseNumber(ptrPath) {
    const start = pos;
    if (text[pos] === "-") pos++;
    if (pos >= n) throw new URTError("invalid_json", "Invalid number");
    if (text[pos] === "0") {
      pos++;
      if (pos < n && text[pos] >= "0" && text[pos] <= "9") {
        throw new URTError("invalid_json", "Leading zero in number");
      }
    } else if (text[pos] >= "1" && text[pos] <= "9") {
      while (pos < n && text[pos] >= "0" && text[pos] <= "9") pos++;
    } else {
      throw new URTError("invalid_json", "Invalid number");
    }
    let isFloat = false;
    if (pos < n && text[pos] === ".") {
      isFloat = true;
      pos++;
      if (pos >= n || text[pos] < "0" || text[pos] > "9") {
        throw new URTError("invalid_json", "Fraction requires digits");
      }
      while (pos < n && text[pos] >= "0" && text[pos] <= "9") pos++;
    }
    if (pos < n && (text[pos] === "e" || text[pos] === "E")) {
      isFloat = true;
      pos++;
      if (pos < n && (text[pos] === "+" || text[pos] === "-")) pos++;
      if (pos >= n || text[pos] < "0" || text[pos] > "9") {
        throw new URTError("invalid_json", "Exponent requires digits");
      }
      while (pos < n && text[pos] >= "0" && text[pos] <= "9") pos++;
    }
    const lexeme = text.slice(start, pos);
    if (!isFloat) {
      const bi = BigInt(lexeme);
      if (bi < -MAX_SAFE_INT_BIG || bi > MAX_SAFE_INT_BIG) {
        throw new URTError("invalid_canonical_json", `Unsafe integer outside RFC 8785 / IEEE-754 safe range: ${lexeme}`);
      }
      return Number(lexeme);
    }
    lexicalFloats.add(ptrPath);
    const num = Number(lexeme);
    if (!Number.isFinite(num)) {
      throw new URTError("invalid_canonical_json", "Nonfinite floating-point value");
    }
    return num;
  }

  function parseValue(ptrPath) {
    skipWs();
    if (pos >= n) throw new URTError("invalid_json", "Unexpected end of JSON");
    const ch = text[pos];
    if (ch === "{") {
      pos++;
      skipWs();
      const obj = Object.create(null);
      const seen = new Set();
      if (text[pos] === "}") {
        pos++;
        return obj;
      }
      while (true) {
        skipWs();
        if (text[pos] !== '"') throw new URTError("invalid_json", "Expected object key string");
        const key = parseString();
        if (seen.has(key)) {
          throw new URTError("duplicate_json_key", key);
        }
        seen.add(key);
        skipWs();
        if (text[pos] !== ":") throw new URTError("invalid_json", "Expected ':'");
        pos++;
        const childPtr = `${ptrPath}/${key.replace(/~/g, "~0").replace(/\//g, "~1")}`;
        obj[key] = parseValue(childPtr);
        skipWs();
        if (text[pos] === "}") {
          pos++;
          return obj;
        }
        if (text[pos] !== ",") throw new URTError("invalid_json", "Expected ',' or '}'");
        pos++;
      }
    }
    if (ch === "[") {
      pos++;
      skipWs();
      const arr = [];
      if (text[pos] === "]") {
        pos++;
        return arr;
      }
      let idx = 0;
      while (true) {
        arr.push(parseValue(`${ptrPath}/${idx++}`));
        skipWs();
        if (text[pos] === "]") {
          pos++;
          return arr;
        }
        if (text[pos] !== ",") throw new URTError("invalid_json", "Expected ',' or ']'");
        pos++;
      }
    }
    if (ch === '"') return parseString();
    if (ch === "t" && text.startsWith("true", pos)) { pos += 4; return true; }
    if (ch === "f" && text.startsWith("false", pos)) { pos += 5; return false; }
    if (ch === "n" && text.startsWith("null", pos)) { pos += 4; return null; }
    if (ch === "-" || (ch >= "0" && ch <= "9")) return parseNumber(ptrPath);
    throw new URTError("invalid_json", `Unexpected token at offset ${pos}`);
  }

  const value = parseValue("");
  skipWs();
  if (pos !== n) throw new URTError("invalid_json", "Trailing characters after JSON value");
  return { value, lexicalFloats };
}

function canonicalString(str) {
  let out = '"';
  for (let i = 0; i < str.length; i++) {
    const c = str.charCodeAt(i);
    if (c >= 0xd800 && c <= 0xdbff) {
      const next = str.charCodeAt(i + 1);
      if (!(next >= 0xdc00 && next <= 0xdfff)) {
        throw new URTError("invalid_canonical_json", "Lone surrogate in string");
      }
      out += str[i] + str[i + 1];
      i++;
      continue;
    }
    if (c >= 0xdc00 && c <= 0xdfff) {
      throw new URTError("invalid_canonical_json", "Lone surrogate in string");
    }
    if (c === 0x22) out += '\\"';
    else if (c === 0x5c) out += "\\\\";
    else if (c === 0x08) out += "\\b";
    else if (c === 0x0c) out += "\\f";
    else if (c === 0x0a) out += "\\n";
    else if (c === 0x0d) out += "\\r";
    else if (c === 0x09) out += "\\t";
    else if (c < 0x20) out += "\\u" + c.toString(16).padStart(4, "0");
    else out += str[i];
  }
  return out + '"';
}

function jcsSerialize(val) {
  if (val === null) return "null";
  if (val === true) return "true";
  if (val === false) return "false";
  if (typeof val === "number") {
    if (!Number.isFinite(val)) throw new URTError("invalid_canonical_json", "Nonfinite number");
    if (Object.is(val, -0)) return "0";
    return JSON.stringify(val);
  }
  if (typeof val === "string") return canonicalString(val);
  if (Array.isArray(val)) return "[" + val.map(jcsSerialize).join(",") + "]";
  if (typeof val === "object") {
    const keys = Object.keys(val).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
    return "{" + keys.map((k) => canonicalString(k) + ":" + jcsSerialize(val[k])).join(",") + "}";
  }
  throw new URTError("invalid_canonical_json", `Unsupported type ${typeof val}`);
}

function canonicalBytes(val) {
  return Buffer.from(jcsSerialize(val), "utf8");
}

function digestValue(val) {
  return sha256Hex(canonicalBytes(val));
}

function referenceUri(normDoc) {
  return "urt:v1:sha256:" + digestValue(normDoc);
}

// ---------------- RFC 8536 TZif v1/v2/v3 Binary Parser ----------------

function parsePosixOffset(str, posObj) {
  let sign = 1;
  if (str[posObj.i] === "+") { posObj.i++; sign = 1; }
  else if (str[posObj.i] === "-") { posObj.i++; sign = -1; }
  const hMatch = /^[0-9]{1,3}/.exec(str.slice(posObj.i));
  if (!hMatch) throw new URTError("invalid_tzif", "Bad POSIX offset hour");
  posObj.i += hMatch[0].length;
  let mm = 0;
  let ss = 0;
  if (str[posObj.i] === ":") {
    posObj.i++;
    const mMatch = /^[0-9]{2}/.exec(str.slice(posObj.i));
    if (!mMatch) throw new URTError("invalid_tzif", "Bad POSIX offset minute");
    mm = Number(mMatch[0]);
    posObj.i += 2;
    if (str[posObj.i] === ":") {
      posObj.i++;
      const sMatch = /^[0-9]{2}/.exec(str.slice(posObj.i));
      if (!sMatch) throw new URTError("invalid_tzif", "Bad POSIX offset second");
      ss = Number(sMatch[0]);
      posObj.i += 2;
    }
  }
  const mag = Number(hMatch[0]) * 3600 + mm * 60 + ss;
  // POSIX sign is inverted relative to UTC east offset (CET-1 => UTC+1)
  return -(sign * mag);
}

function parsePosixAbbr(str, posObj) {
  if (str[posObj.i] === "<") {
    posObj.i++;
    const end = str.indexOf(">", posObj.i);
    if (end < 0) throw new URTError("invalid_tzif", "Unterminated POSIX abbr");
    const name = str.slice(posObj.i, end);
    posObj.i = end + 1;
    return name;
  }
  const match = /^[A-Za-z]+/.exec(str.slice(posObj.i));
  if (!match) throw new URTError("invalid_tzif", "Bad POSIX abbr");
  posObj.i += match[0].length;
  return match[0];
}

function parsePosixRuleDate(spec) {
  const [datePart, timePart = "02:00:00"] = spec.split("/");
  const timeMatch = /^([+-]?[0-9]{1,3})(?::([0-9]{2})(?::([0-9]{2}))?)?$/.exec(timePart);
  if (!timeMatch) throw new URTError("invalid_tzif", `Bad POSIX transition time ${timePart}`);
  const timeSec =
    Number(timeMatch[1]) * 3600 +
    (timeMatch[1].startsWith("-") ? -1 : 1) * ((Number(timeMatch[2] || 0) * 60) + Number(timeMatch[3] || 0));

  if (datePart.startsWith("M")) {
    const parts = datePart.slice(1).split(".").map(Number);
    return { kind: "M", month: parts[0], week: parts[1], day: parts[2], timeSec };
  }
  if (datePart.startsWith("J")) {
    return { kind: "J", day: Number(datePart.slice(1)), timeSec };
  }
  return { kind: "n", day: Number(datePart), timeSec };
}

function evalPosixRuleUtc(year, rule, priorUtcOffsetSec) {
  let dayOrd;
  if (rule.kind === "M") {
    const dim = daysInMonth(year, rule.month);
    const firstOrd = daysFromCivil(year, rule.month, 1);
    const firstSun0 = (weekdayMon0(firstOrd) + 1) % 7; // Sun=0..Sat=6
    const offset = (rule.day - firstSun0 + 7) % 7;
    let dom = 1 + offset + (rule.week - 1) * 7;
    while (dom > dim) dom -= 7;
    dayOrd = daysFromCivil(year, rule.month, dom);
  } else if (rule.kind === "J") {
    const doy0 = rule.day <= 59 || isLeapYear(year) ? rule.day - 1 : rule.day;
    dayOrd = daysFromCivil(year, 1, 1) + BigInt(doy0);
  } else {
    dayOrd = daysFromCivil(year, 1, 1) + BigInt(rule.day);
  }
  const localSec = dayOrd * 86400n + BigInt(rule.timeSec);
  return localSec - BigInt(priorUtcOffsetSec);
}

function parsePosixTz(text) {
  const s = text.trim();
  if (!s) return null;
  const p = { i: 0 };
  parsePosixAbbr(s, p);
  const stdOffset = parsePosixOffset(s, p);
  if (p.i >= s.length) {
    return { stdOffset, dstOffset: stdOffset, startRule: null, endRule: null };
  }
  parsePosixAbbr(s, p);
  let dstOffset = stdOffset + 3600;
  if (p.i < s.length && s[p.i] !== ",") {
    dstOffset = parsePosixOffset(s, p);
  }
  if (s[p.i] !== ",") {
    return { stdOffset, dstOffset, startRule: null, endRule: null };
  }
  const rest = s.slice(p.i + 1).split(",");
  if (rest.length !== 2) throw new URTError("invalid_tzif", "POSIX rule needs start,end");
  return {
    stdOffset,
    dstOffset,
    startRule: parsePosixRuleDate(rest[0]),
    endRule: parsePosixRuleDate(rest[1]),
  };
}

function parseTzifBuffer(buf) {
  if (buf.length < 44 || buf.subarray(0, 4).toString("ascii") !== "TZif") {
    throw new URTError("invalid_tzif", "Missing TZif magic header");
  }
  const versionChar = String.fromCharCode(buf[4]);
  function readHeader(off) {
    return {
      isutcnt: buf.readUInt32BE(off + 20),
      isstdcnt: buf.readUInt32BE(off + 24),
      leapcnt: buf.readUInt32BE(off + 28),
      timecnt: buf.readUInt32BE(off + 32),
      typecnt: buf.readUInt32BE(off + 36),
      charcnt: buf.readUInt32BE(off + 40),
    };
  }
  const h1 = readHeader(0);
  let off = 44;
  let transitions = [];
  let typeIndices = [];
  let ttinfos = [];
  let posixTz = null;

  if (versionChar === "\0" || versionChar === "1") {
    for (let i = 0; i < h1.timecnt; i++) { transitions.push(BigInt(buf.readInt32BE(off))); off += 4; }
    for (let i = 0; i < h1.timecnt; i++) { typeIndices.push(buf[off++]); }
    for (let i = 0; i < h1.typecnt; i++) {
      ttinfos.push({ utoff: buf.readInt32BE(off), isdst: buf[off + 4] !== 0 });
      off += 6;
    }
  } else {
    // Skip v1 data block
    off += h1.timecnt * 4 + h1.timecnt + h1.typecnt * 6 + h1.charcnt + h1.leapcnt * 8 + h1.isstdcnt + h1.isutcnt;
    if (buf.subarray(off, off + 4).toString("ascii") !== "TZif") {
      throw new URTError("invalid_tzif", "Missing v2/v3 TZif header");
    }
    const h2 = readHeader(off);
    off += 44;
    for (let i = 0; i < h2.timecnt; i++) { transitions.push(buf.readBigInt64BE(off)); off += 8; }
    for (let i = 0; i < h2.timecnt; i++) { typeIndices.push(buf[off++]); }
    for (let i = 0; i < h2.typecnt; i++) {
      ttinfos.push({ utoff: buf.readInt32BE(off), isdst: buf[off + 4] !== 0 });
      off += 6;
    }
    off += h2.charcnt + h2.leapcnt * 12 + h2.isstdcnt + h2.isutcnt;
    if (off < buf.length && buf[off] === 0x0a) {
      const endNl = buf.indexOf(0x0a, off + 1);
      if (endNl > off + 1) {
        posixTz = parsePosixTz(buf.subarray(off + 1, endNl).toString("utf8"));
      }
    }
  }
  let preTransitionOffset = ttinfos[0]?.utoff ?? 0;
  for (const info of ttinfos) {
    if (!info.isdst) { preTransitionOffset = info.utoff; break; }
  }
  return { transitions, typeIndices, ttinfos, preTransitionOffset, posixTz };
}

function zoneOffsetSeconds(zoneObj, utcSec) {
  const { transitions, typeIndices, ttinfos, preTransitionOffset, posixTz } = zoneObj;
  if (transitions.length === 0) {
    if (posixTz) return posixOffsetAt(posixTz, utcSec);
    return preTransitionOffset;
  }
  if (utcSec < transitions[0]) {
    return preTransitionOffset;
  }
  if (utcSec >= transitions[transitions.length - 1]) {
    if (posixTz) return posixOffsetAt(posixTz, utcSec);
    return ttinfos[typeIndices[transitions.length - 1]].utoff;
  }
  let lo = 0;
  let hi = transitions.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (transitions[mid] <= utcSec) lo = mid;
    else hi = mid - 1;
  }
  return ttinfos[typeIndices[lo]].utoff;
}

function posixOffsetAt(posixTz, utcSec) {
  if (!posixTz.startRule || !posixTz.endRule) return posixTz.stdOffset;
  const approxYear = civilFromDays(floorDivBig(utcSec, 86400n)).y;
  for (const year of [approxYear - 1, approxYear, approxYear + 1]) {
    const startUtc = evalPosixRuleUtc(year, posixTz.startRule, posixTz.stdOffset);
    const endUtc = evalPosixRuleUtc(year, posixTz.endRule, posixTz.dstOffset);
    if (startUtc <= endUtc) {
      if (utcSec >= startUtc && utcSec < endUtc) return posixTz.dstOffset;
    } else {
      // Southern hemisphere DST crosses Dec/Jan
      const prevStart = evalPosixRuleUtc(year - 1, posixTz.startRule, posixTz.stdOffset);
      if (utcSec >= prevStart && utcSec < endUtc) return posixTz.dstOffset;
      if (utcSec >= startUtc) {
        const nextEnd = evalPosixRuleUtc(year + 1, posixTz.endRule, posixTz.dstOffset);
        if (utcSec < nextEnd) return posixTz.dstOffset;
      }
    }
  }
  return posixTz.stdOffset;
}

function resolveLocal(y, m, d, hh, mm, ss, zoneObj) {
  const ord = daysFromCivil(y, m, d);
  const nominalSec = ord * 86400n + BigInt(hh * 3600 + mm * 60 + ss);
  const candidateOffsets = new Set([
    zoneOffsetSeconds(zoneObj, nominalSec - 86400n),
    zoneOffsetSeconds(zoneObj, nominalSec),
    zoneOffsetSeconds(zoneObj, nominalSec + 86400n),
  ]);
  for (const t of zoneObj.transitions) {
    if (t >= nominalSec - 90000n && t <= nominalSec + 90000n) {
      candidateOffsets.add(zoneOffsetSeconds(zoneObj, t - 1n));
      candidateOffsets.add(zoneOffsetSeconds(zoneObj, t));
    }
  }
  const matches = [];
  for (const off of candidateOffsets) {
    const candUtc = nominalSec - BigInt(off);
    if (zoneOffsetSeconds(zoneObj, candUtc) === off) {
      matches.push(candUtc);
    }
  }
  if (matches.length === 0) return null;
  matches.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  return matches[0];
}

// ---------------- URT v1 Core (Instants, Durations, Model, URI, Expand) ----------------

const STAMP_RE = /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?(Z|([+-])([0-9]{2}):([0-9]{2}))(?:\[(!)?([A-Za-z0-9_+./-]+)\])?$/;
const LOCAL_RE = /^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})$/;
const DURATION_RE = /^(-)?PT(?:([0-9]+)H)?(?:([0-9]+)M)?(?:([0-9]+)S)?$/;
const ANCHOR_RE = /^[A-Za-z][A-Za-z0-9+.-]*:[\x21-\x7e]+$/;

function validateCivilCalendar(y, m, d, hh, mm, ss) {
  if (y < 1 || y > 9999 || m < 1 || m > 12) return false;
  if (d < 1 || d > daysInMonth(y, m)) return false;
  if (hh < 0 || hh > 23 || mm < 0 || mm > 59 || ss < 0 || ss > 59) return false;
  return true;
}

function getZone(bundle, tzid) {
  if (typeof tzid !== "string" || !tzid || tzid.length > 255) {
    throw new URTError("timezone_unavailable", "tzid must be a nonempty IANA zone key");
  }
  const parts = tzid.split("/");
  if (parts.some((p) => p === "" || p === "." || p === ".." || !/^[A-Za-z0-9_.+-]+$/.test(p))) {
    throw new URTError("timezone_unavailable", "tzid traversal refused");
  }
  const entry = bundle.zones.get(tzid);
  if (!entry) {
    throw new URTError("timezone_unavailable", `Zone ${tzid} absent from pinned TZif bundle`);
  }
  return entry;
}

function parseInstantUs(text, bundle) {
  if (typeof text !== "string" || text.length > 200) {
    throw new URTError("invalid_instant", "Expected bounded RFC3339 timestamp string");
  }
  const match = STAMP_RE.exec(text);
  if (!match) {
    throw new URTError("invalid_instant", "Expected YYYY-MM-DDTHH:MM:SS[.ffffff]Z or numeric offset");
  }
  const y = Number(match[1]);
  const m = Number(match[2]);
  const d = Number(match[3]);
  const hh = Number(match[4]);
  const mm = Number(match[5]);
  const ss = Number(match[6]);
  const fracStr = match[7] || "";
  const us = fracStr ? Number(fracStr.padEnd(6, "0")) : 0;
  const offsetToken = match[8];
  const offSign = match[9];
  const offH = match[10] ? Number(match[10]) : 0;
  const offM = match[11] ? Number(match[11]) : 0;
  const zoneId = match[13] || null;

  if (offsetToken === "-00:00") {
    throw new URTError("unknown_offset", "URT v1 rejects -00:00");
  }
  if (offsetToken !== "Z" && (offH > 23 || offM > 59)) {
    throw new URTError("invalid_instant", "Invalid numeric UTC offset");
  }
  if (!validateCivilCalendar(y, m, d, hh, mm, ss)) {
    throw new URTError("invalid_instant", "Invalid civil date/time or unsupported leap second");
  }
  const offsetSec = offsetToken === "Z" ? 0 : (offSign === "-" ? -1 : 1) * (offH * 3600 + offM * 60);
  const localSec = daysFromCivil(y, m, d) * 86400n + BigInt(hh * 3600 + mm * 60 + ss);
  const utcSec = localSec - BigInt(offsetSec);
  const utcUs = utcSec * 1_000_000n + BigInt(us);
  if (utcUs < MIN_EPOCH_US || utcUs > MAX_EPOCH_US) {
    throw new URTError("invalid_instant", "Converted UTC timestamp outside supported range 0001..9999");
  }
  if (zoneId !== null) {
    const zoneEntry = getZone(bundle, zoneId);
    const actualOff = zoneOffsetSeconds(zoneEntry.parsed, utcSec);
    if (offsetToken !== "Z") {
      if (actualOff !== offsetSec) {
        throw new URTError("offset_zone_mismatch", "Numeric offset conflicts with pinned IANA zone data");
      }
      const localCheckSec = utcSec + BigInt(actualOff);
      const localOrd = floorDivBig(localCheckSec, 86400n);
      const tod = Number(localCheckSec - localOrd * 86400n);
      const civil = civilFromDays(localOrd);
      if (civil.y !== y || civil.m !== m || civil.d !== d || Math.floor(tod / 3600) !== hh || Math.floor((tod % 3600) / 60) !== mm || tod % 60 !== ss) {
        throw new URTError("offset_zone_mismatch", "Local wall time conflicts with pinned IANA zone data");
      }
    }
  }
  return utcUs;
}

function formatInstantUs(utcUs) {
  if (utcUs < MIN_EPOCH_US || utcUs > MAX_EPOCH_US) {
    throw new URTError("invalid_instant", "UTC timestamp out of range");
  }
  const totalSec = floorDivBig(utcUs, 1_000_000n);
  const us = Number(utcUs - totalSec * 1_000_000n);
  const ord = floorDivBig(totalSec, 86400n);
  const tod = Number(totalSec - ord * 86400n);
  const { y, m, d } = civilFromDays(ord);
  const hh = Math.floor(tod / 3600);
  const mm = Math.floor((tod % 3600) / 60);
  const ss = tod % 60;
  let res = `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}T${String(hh).padStart(2, "0")}:${String(mm).padStart(2, "0")}:${String(ss).padStart(2, "0")}`;
  if (us !== 0) {
    res += "." + String(us).padStart(6, "0").replace(/0+$/, "");
  }
  return res + "Z";
}

function parseDurationSec(text, allowNegative = false) {
  if (typeof text !== "string" || text.length > 80) {
    throw new URTError("invalid_duration", "Expected elapsed PT duration");
  }
  const match = DURATION_RE.exec(text);
  if (!match || (match[2] === undefined && match[3] === undefined && match[4] === undefined)) {
    throw new URTError("invalid_duration", "Unsupported duration format");
  }
  if (match[1] && !allowNegative) {
    throw new URTError("invalid_duration", "Negative duration not allowed here");
  }
  const secs = BigInt(match[2] || 0) * 3600n + BigInt(match[3] || 0) * 60n + BigInt(match[4] || 0);
  if (secs > MAX_DURATION_SECONDS) {
    throw new URTError("duration_limit", "Duration exceeds bound");
  }
  return match[1] ? -secs : secs;
}

function formatDurationSec(secs) {
  const abs = secs < 0n ? -secs : secs;
  return (secs < 0n ? "-" : "") + `PT${abs}S`;
}

function normalizeExdates(val, bundle) {
  if (!Array.isArray(val) || val.length > 1024) {
    throw new URTError("invalid_exdates", "exdates must be array <= 1024");
  }
  const set = new Set(val.map((v) => parseInstantUs(v, bundle)));
  return Array.from(set).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)).map(formatInstantUs);
}

function parseRrule(text, startY, startM, startD) {
  if (typeof text !== "string" || !text || text.length > 1024 || !/^[\x00-\x7f]+$/.test(text)) {
    throw new URTError("invalid_rrule", "RRULE must be bounded nonempty ASCII");
  }
  const fields = new Map();
  for (const part of text.toUpperCase().split(";")) {
    const eq = part.indexOf("=");
    if (eq <= 0 || eq !== part.lastIndexOf("=")) {
      throw new URTError("invalid_rrule", "RRULE part must be KEY=VALUE");
    }
    const key = part.slice(0, eq);
    const value = part.slice(eq + 1);
    if (!RULE_KEYS.has(key) || fields.has(key) || !value || /\s/.test(part)) {
      throw new URTError("invalid_rrule", `Unsupported or duplicate RRULE part ${key}`);
    }
    fields.set(key, value);
  }
  const frequency = fields.get("FREQ");
  if (!["DAILY", "WEEKLY", "MONTHLY"].includes(frequency)) {
    throw new URTError("invalid_rrule", "Unsupported FREQ");
  }
  function posInt(raw, max) {
    if (!/^[0-9]{1,10}$/.test(raw)) throw new URTError("invalid_rrule", "Positive integer expected");
    const v = Number(raw);
    if (v < 1 || v > max) throw new URTError("invalid_rrule", "Integer out of range");
    return v;
  }
  const interval = posInt(fields.get("INTERVAL") || "1", 10000);
  if ((fields.get("WKST") || "MO") !== "MO") throw new URTError("invalid_rrule", "Only WKST=MO supported");
  if (fields.has("COUNT") && fields.has("UNTIL")) throw new URTError("invalid_rrule", "COUNT and UNTIL mutually exclusive");
  const count = fields.has("COUNT") ? posInt(fields.get("COUNT"), 100000) : null;
  let untilSec = null;
  if (fields.has("UNTIL")) {
    const u = fields.get("UNTIL");
    const um = /^([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})([0-9]{2})Z$/.exec(u);
    if (!um) throw new URTError("invalid_rrule", "Invalid UNTIL syntax");
    const uy = Number(um[1]), umon = Number(um[2]), ud = Number(um[3]);
    const uh = Number(um[4]), umin = Number(um[5]), us = Number(um[6]);
    if (!validateCivilCalendar(uy, umon, ud, uh, umin, us)) throw new URTError("invalid_rrule", "Invalid UNTIL calendar date");
    untilSec = daysFromCivil(uy, umon, ud) * 86400n + BigInt(uh * 3600 + umin * 60 + us);
  }
  if (fields.has("BYDAY") && frequency !== "WEEKLY") throw new URTError("invalid_rrule", "BYDAY only with WEEKLY");
  if (fields.has("BYMONTHDAY") && frequency !== "MONTHLY") throw new URTError("invalid_rrule", "BYMONTHDAY only with MONTHLY");

  const startOrd = daysFromCivil(startY, startM, startD);
  const startWd = weekdayMon0(startOrd);
  let weekdays = [];
  let monthdays = [];
  if (frequency === "WEEKLY") {
    const names = (fields.get("BYDAY") || WEEKDAYS[startWd]).split(",");
    const set = new Set();
    for (const nm of names) {
      const idx = WEEKDAYS.indexOf(nm);
      if (idx < 0) throw new URTError("invalid_rrule", "Bad BYDAY token");
      set.add(idx);
    }
    weekdays = Array.from(set).sort((a, b) => a - b);
    if (!weekdays.includes(startWd)) throw new URTError("invalid_schedule", "DTSTART must match BYDAY");
  }
  if (frequency === "MONTHLY") {
    const toks = (fields.get("BYMONTHDAY") || String(startD)).split(",");
    const set = new Set();
    for (const tok of toks) {
      if (!/^[+-]?[0-9]{1,2}$/.test(tok)) throw new URTError("invalid_rrule", "Bad BYMONTHDAY token");
      const val = Number(tok);
      if (val === 0 || val < -31 || val > 31) throw new URTError("invalid_rrule", "BYMONTHDAY out of range");
      set.add(val);
    }
    monthdays = Array.from(set).sort((a, b) => a - b);
    const dim = daysInMonth(startY, startM);
    const matching = new Set(monthdays.map((v) => (v > 0 ? v : dim + 1 + v)));
    if (!matching.has(startD)) throw new URTError("invalid_schedule", "DTSTART must match BYMONTHDAY");
  }
  const canonicalParts = [`FREQ=${frequency}`, `INTERVAL=${interval}`];
  if (weekdays.length) {
    canonicalParts.push("BYDAY=" + weekdays.map((i) => WEEKDAYS[i]).join(","));
    canonicalParts.push("WKST=MO");
  }
  if (monthdays.length) {
    canonicalParts.push("BYMONTHDAY=" + monthdays.map(String).join(","));
  }
  if (count !== null) canonicalParts.push(`COUNT=${count}`);
  if (untilSec !== null) canonicalParts.push(`UNTIL=${fields.get("UNTIL")}`);
  return { frequency, interval, weekdays, monthdays, count, untilSec, canonical: canonicalParts.join(";") };
}

function normalizeDescriptor(doc, bundle, lexicalFloats = null) {
  if (doc === null || typeof doc !== "object" || Array.isArray(doc) || doc.urt !== "1" || typeof doc.kind !== "string") {
    throw new URTError("invalid_descriptor", "Expected URT v1 object");
  }
  const kind = doc.kind;
  const specMap = {
    instant: [["at"], []],
    interval: [["start", "end"], []],
    relative: [["anchor", "offset"], []],
    rate: [["start", "every"], ["count", "until", "exdates"]],
    schedule: [["dtstart", "tzid", "tzdb", "rrule"], ["exdates"]],
  };
  if (!(kind in specMap)) throw new URTError("invalid_descriptor", `Unknown kind ${kind}`);
  if (canonicalBytes(doc).byteLength > MAX_DESCRIPTOR_BYTES) {
    throw new URTError("descriptor_limit", "Descriptor exceeds 64 KiB");
  }
  const [req, opt] = specMap[kind];
  const allowed = new Set(["urt", "kind", ...req, ...opt]);
  for (const r of req) {
    if (!(r in doc)) throw new URTError(kind === "schedule" ? "invalid_schedule" : "invalid_descriptor_fields", `Missing ${r}`);
  }
  for (const k of Object.keys(doc)) {
    if (!allowed.has(k)) throw new URTError(kind === "schedule" ? "invalid_schedule" : "invalid_descriptor_fields", `Disallowed field ${k}`);
  }

  let result = { urt: "1", kind };
  if (kind === "instant") {
    result.at = formatInstantUs(parseInstantUs(doc.at, bundle));
  } else if (kind === "interval") {
    const startUs = parseInstantUs(doc.start, bundle);
    const endUs = parseInstantUs(doc.end, bundle);
    if (startUs >= endUs) throw new URTError("invalid_interval", "Interval must have start < end");
    result.start = formatInstantUs(startUs);
    result.end = formatInstantUs(endUs);
  } else if (kind === "relative") {
    const a = doc.anchor;
    if (
      typeof a !== "string" ||
      a.length > 2048 ||
      !ANCHOR_RE.test(a) ||
      /[<>"{}|\\^`]/.test(a) ||
      /%(?![0-9A-Fa-f]{2})/.test(a)
    ) {
      throw new URTError("invalid_anchor", "Invalid anchor URI");
    }
    result.anchor = a;
    result.offset = formatDurationSec(parseDurationSec(doc.offset, true));
  } else if (kind === "rate") {
    const startUs = parseInstantUs(doc.start, bundle);
    const everySec = parseDurationSec(doc.every, false);
    if (everySec <= 0n) throw new URTError("invalid_rate", "every must be positive");
    result.start = formatInstantUs(startUs);
    result.every = formatDurationSec(everySec);
    if ("count" in doc && "until" in doc) throw new URTError("invalid_rate", "count and until mutually exclusive");
    if ("count" in doc) {
      const c = doc.count;
      const isLexFloat = lexicalFloats !== null && lexicalFloats.has("/count");
      if (isLexFloat || typeof c !== "number" || !Number.isInteger(c) || c < 1 || c > 100000) {
        throw new URTError("invalid_count", "count must be integer in [1, 100000]");
      }
      result.count = c;
    }
    if ("until" in doc) {
      const u = parseInstantUs(doc.until, bundle);
      if (u < startUs) throw new URTError("invalid_rate", "until precedes start");
      result.until = formatInstantUs(u);
    }
    if ("exdates" in doc) {
      const ex = normalizeExdates(doc.exdates, bundle);
      if (ex.length) result.exdates = ex;
    }
  } else if (kind === "schedule") {
    for (const k of Object.keys(doc)) {
      if (!SCHEDULE_KEYS.has(k)) throw new URTError("invalid_schedule", `Disallowed schedule key ${k}`);
    }
    const zoneEntry = getZone(bundle, doc.tzid);
    if (
      doc.tzdb === null ||
      typeof doc.tzdb !== "object" ||
      Array.isArray(doc.tzdb) ||
      Object.keys(doc.tzdb).length !== 2 ||
      doc.tzdb.iana !== bundle.iana ||
      doc.tzdb.sha256 !== zoneEntry.sha256
    ) {
      throw new URTError("tzdb_mismatch", "Schedule tzdb metadata does not match pinned bundle bytes");
    }
    if (typeof doc.dtstart !== "string") throw new URTError("invalid_local_time", "dtstart must be string");
    const lm = LOCAL_RE.exec(doc.dtstart);
    if (!lm) throw new URTError("invalid_local_time", "Invalid dtstart local time");
    const sy = Number(lm[1]), sm = Number(lm[2]), sd = Number(lm[3]);
    const sh = Number(lm[4]), smin = Number(lm[5]), ss = Number(lm[6]);
    if (!validateCivilCalendar(sy, sm, sd, sh, smin, ss)) throw new URTError("invalid_local_time", "Invalid civil calendar dtstart");
    const rule = parseRrule(doc.rrule, sy, sm, sd);
    const startUtcSec = resolveLocal(sy, sm, sd, sh, smin, ss, zoneEntry.parsed);
    if (startUtcSec === null) throw new URTError("invalid_schedule", "DTSTART is a nonexistent local time");
    if (rule.untilSec !== null && rule.untilSec < startUtcSec) {
      throw new URTError("invalid_schedule", "UNTIL precedes resolved DTSTART");
    }
    const normDtstart = `${lm[1]}-${lm[2]}-${lm[3]}T${lm[4]}:${lm[5]}:${lm[6]}`;
    result = {
      urt: "1",
      kind: "schedule",
      dtstart: normDtstart,
      tzid: doc.tzid,
      tzdb: { iana: bundle.iana, sha256: zoneEntry.sha256 },
      rrule: rule.canonical,
    };
    if ("exdates" in doc) {
      const ex = normalizeExdates(doc.exdates, bundle);
      if (ex.length) result.exdates = ex;
    }
  }
  return result;
}

function toUri(doc, bundle, inline = false) {
  const norm = normalizeDescriptor(doc, bundle);
  if (!inline) return referenceUri(norm);
  if (norm.kind === "instant") return "urt:v1:instant:" + norm.at;
  if (norm.kind === "interval") return "urt:v1:interval:" + norm.start + "/" + norm.end;
  const b64 = canonicalBytes(norm).toString("base64url");
  return "urt:v1:json:" + b64;
}

function parseUri(value, bundle, registryMap = null) {
  if (typeof value !== "string" || value.length > MAX_URI_LENGTH || !/^[\x00-\x7f]*$/.test(value)) {
    throw new URTError("invalid_uri", "Expected bounded ASCII URI");
  }
  if (value.slice(0, 4).toLowerCase() !== "urt:") {
    throw new URTError("unsupported_scheme", "Only experimental urt: URIs are accepted");
  }
  const canonicalPrefix = "urt:" + value.slice(4);
  if (/[?#%[\]\\ ]/.test(canonicalPrefix)) {
    throw new URTError("invalid_uri", "Forbidden query/fragment/percent/bracket/space in URI");
  }
  if (/^urt:v1:sha256:[0-9a-f]{64}$/.test(canonicalPrefix)) {
    if (!registryMap || !Object.prototype.hasOwnProperty.call(registryMap, canonicalPrefix)) {
      throw new URTError("unresolved_reference", "No local registry entry");
    }
    const norm = normalizeDescriptor(registryMap[canonicalPrefix], bundle);
    if (referenceUri(norm) !== canonicalPrefix) {
      throw new URTError("reference_mismatch", "Registry body mismatch");
    }
    return norm;
  }
  if (canonicalPrefix.startsWith("urt:v1:instant:")) {
    return normalizeDescriptor({ urt: "1", kind: "instant", at: canonicalPrefix.slice("urt:v1:instant:".length) }, bundle);
  }
  if (canonicalPrefix.startsWith("urt:v1:interval:")) {
    const pair = canonicalPrefix.slice("urt:v1:interval:".length).split("/");
    if (pair.length !== 2) throw new URTError("invalid_uri", "Interval requires start/end");
    return normalizeDescriptor({ urt: "1", kind: "interval", start: pair[0], end: pair[1] }, bundle);
  }
  if (canonicalPrefix.startsWith("urt:v1:json:")) {
    const encoded = canonicalPrefix.slice("urt:v1:json:".length);
    if (!encoded || !/^[A-Za-z0-9_-]+$/.test(encoded)) {
      throw new URTError("invalid_uri", "Expected unpadded base64url");
    }
    const rawBuf = Buffer.from(encoded, "base64url");
    if (rawBuf.toString("base64url") !== encoded) {
      throw new URTError("invalid_uri", "Noncanonical base64url pad bits or encoding");
    }
    const { value: decoded, lexicalFloats } = parseStrictJson(rawBuf);
    return normalizeDescriptor(decoded, bundle, lexicalFloats);
  }
  throw new URTError("invalid_uri", "Unknown URT version or form");
}

function makeOccurrence(ref, dueUs, endUs = null, nominal = null, ordinal = null) {
  const dueStr = formatInstantUs(dueUs);
  const endStr = endUs !== null ? formatInstantUs(endUs) : null;
  const occId = "urt:v1:occurrence:" + digestValue({
    schema: "urt.occurrence/v1",
    reference: ref,
    due: dueStr,
    end: endStr,
  });
  return { reference: ref, occurrence_id: occId, due: dueStr, end: endStr, nominal, ordinal };
}

function expandDescriptor(doc, bundle, { after, before, limit = 100, max_scan = 100000, anchors = null }, lexicalFloats = null) {
  const afterUs = parseInstantUs(after, bundle);
  const beforeUs = parseInstantUs(before, bundle);
  if (afterUs >= beforeUs) throw new URTError("invalid_range", "after must be < before");
  if (!Number.isInteger(limit) || limit < 1 || limit > 10000) throw new URTError("invalid_limit", "Bad limit");
  if (!Number.isInteger(max_scan) || max_scan < 1 || max_scan > 1000000) throw new URTError("invalid_scan_limit", "Bad max_scan");

  const norm = normalizeDescriptor(doc, bundle, lexicalFloats);
  const ref = referenceUri(norm);
  const kind = norm.kind;

  if (kind === "schedule") {
    const lm = LOCAL_RE.exec(norm.dtstart);
    const sy = Number(lm[1]), sm = Number(lm[2]), sd = Number(lm[3]);
    const sh = Number(lm[4]), smin = Number(lm[5]), ss = Number(lm[6]);
    const startOrd = daysFromCivil(sy, sm, sd);
    const zoneEntry = getZone(bundle, norm.tzid);
    const rule = parseRrule(norm.rrule, sy, sm, sd);
    const afterSec = floorDivBig(afterUs, 1_000_000n);
    const beforeSec = floorDivBig(beforeUs + 999_999n, 1_000_000n);
    const exSet = new Set((norm.exdates || []).map((s) => parseInstantUs(s, bundle)));

    const afterOrd = floorDivBig(afterSec, 86400n);
    const earliestOrd = afterOrd - 1n > MIN_DAYS ? afterOrd - 1n : MIN_DAYS;
    const upperSec = rule.untilSec === null ? beforeSec : (beforeSec < rule.untilSec ? beforeSec : rule.untilSec);
    const upperOrd = floorDivBig(upperSec, 86400n) + 1n;
    const latestOrd = upperOrd < MAX_DAYS ? upperOrd : MAX_DAYS;

    let bucketIndex = 0;
    if (rule.count === null) {
      if (rule.frequency === "MONTHLY") {
        const earliestCivil = civilFromDays(earliestOrd);
        const diff = (earliestCivil.y - sy) * 12 + earliestCivil.m - sm;
        bucketIndex = Math.max(0, floorDivInt(diff, rule.interval));
      } else {
        const anchor = rule.frequency === "WEEKLY" ? startOrd - BigInt(weekdayMon0(startOrd)) : startOrd;
        const divisor = BigInt(rule.interval * (rule.frequency === "WEEKLY" ? 7 : 1));
        const q = floorDivBig(earliestOrd - anchor, divisor);
        bucketIndex = q > 0n ? Number(q) : 0;
      }
    }

    let used = 0;
    function takeBudget() {
      used++;
      if (used > max_scan) throw new URTError("scan_limit", "Calendar expansion exceeded max_scan");
    }

    const startMonthZero = (sy - 1) * 12 + (sm - 1);
    const maxMonthZero = 9999 * 12 - 1;
    let generated = 0;
    const output = [];

    while (true) {
      let bucketFirstOrd = null;
      let bucketYear = 0;
      let bucketMonth = 0;
      if (rule.frequency === "MONTHLY") {
        const totalM = startMonthZero + bucketIndex * rule.interval;
        if (totalM <= maxMonthZero) {
          bucketYear = Math.floor(totalM / 12) + 1;
          bucketMonth = (totalM % 12) + 1;
          bucketFirstOrd = daysFromCivil(bucketYear, bucketMonth, 1);
        }
      } else {
        const anchor = rule.frequency === "WEEKLY" ? startOrd - BigInt(weekdayMon0(startOrd)) : startOrd;
        const mult = BigInt(bucketIndex * rule.interval * (rule.frequency === "WEEKLY" ? 7 : 1));
        const cand = anchor + mult;
        if (cand <= MAX_DAYS) bucketFirstOrd = cand;
      }
      if (bucketFirstOrd === null || bucketFirstOrd > latestOrd) break;
      takeBudget();

      let candidateOrds = [];
      if (rule.frequency === "DAILY") {
        takeBudget();
        candidateOrds = [bucketFirstOrd];
      } else if (rule.frequency === "WEEKLY") {
        for (const wd of rule.weekdays) {
          takeBudget();
          const o = bucketFirstOrd + BigInt(wd);
          if (o <= MAX_DAYS) candidateOrds.push(o);
        }
      } else {
        const dim = daysInMonth(bucketYear, bucketMonth);
        const daySet = new Set();
        for (const sel of rule.monthdays) {
          takeBudget();
          const day = sel > 0 ? sel : dim + 1 + sel;
          if (day >= 1 && day <= dim) daySet.add(day);
        }
        candidateOrds = Array.from(daySet).sort((a, b) => a - b).map((day) => daysFromCivil(bucketYear, bucketMonth, day));
      }

      for (const co of candidateOrds) {
        const { y, m, d } = civilFromDays(co);
        if (co < startOrd) continue;
        const dueSec = resolveLocal(y, m, d, sh, smin, ss, zoneEntry.parsed);
        if (dueSec === null || (rule.untilSec !== null && dueSec > rule.untilSec)) continue;
        const ordinal = rule.count !== null ? generated : null;
        generated++;
        const dueUs = dueSec * 1_000_000n;
        if (dueUs >= afterUs && dueUs < beforeUs && !exSet.has(dueUs)) {
          if (output.length >= limit) throw new URTError("occurrence_limit", "Calendar expansion exceeded limit");
          const nominal = `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}T${lm[4]}:${lm[5]}:${lm[6]}`;
          output.push({ dueUs, nominal, occ: makeOccurrence(ref, dueUs, null, nominal, ordinal) });
        }
        if (rule.count !== null && generated >= rule.count) {
          output.sort((a, b) => (a.dueUs < b.dueUs ? -1 : a.dueUs > b.dueUs ? 1 : (a.nominal < b.nominal ? -1 : a.nominal > b.nominal ? 1 : 0)));
          return output.map((x) => x.occ);
        }
      }
      bucketIndex++;
    }
    output.sort((a, b) => (a.dueUs < b.dueUs ? -1 : a.dueUs > b.dueUs ? 1 : (a.nominal < b.nominal ? -1 : a.nominal > b.nominal ? 1 : 0)));
    return output.map((x) => x.occ);
  }

  if (kind === "rate") {
    const startUs = parseInstantUs(norm.start, bundle);
    const stepUs = parseDurationSec(norm.every, false) * 1_000_000n;
    let index = floorDivBig(afterUs - startUs, stepUs);
    if (index < 0n) index = 0n;
    if (startUs + stepUs * index < afterUs) index++;
    const count = norm.count !== undefined ? BigInt(norm.count) : null;
    const untilUs = norm.until !== undefined ? parseInstantUs(norm.until, bundle) : null;
    const exSet = new Set((norm.exdates || []).map((s) => parseInstantUs(s, bundle)));
    const results = [];
    let scanned = 0;
    while (count === null || index < count) {
      const dueUs = startUs + stepUs * index;
      if (dueUs > MAX_EPOCH_US) break;
      if (dueUs >= beforeUs || (untilUs !== null && dueUs > untilUs)) break;
      scanned++;
      if (scanned > max_scan) throw new URTError("scan_limit", "Rate scan limit exceeded");
      if (!exSet.has(dueUs)) {
        if (results.length >= limit) throw new URTError("occurrence_limit", "Rate occurrence limit exceeded");
        results.push(makeOccurrence(ref, dueUs, null, null, Number(index)));
      }
      index++;
    }
    return results;
  }

  let dueUs;
  let endUs = null;
  if (kind === "relative") {
    if (!anchors || !Object.prototype.hasOwnProperty.call(anchors, norm.anchor)) {
      throw new URTError("unresolved_anchor", `Missing anchor ${norm.anchor}`);
    }
    const baseUs = parseInstantUs(anchors[norm.anchor], bundle);
    const offsetUs = parseDurationSec(norm.offset, true) * 1_000_000n;
    dueUs = baseUs + offsetUs;
    if (dueUs < MIN_EPOCH_US || dueUs > MAX_EPOCH_US) throw new URTError("time_overflow", "Relative result overflow");
  } else if (kind === "interval") {
    dueUs = parseInstantUs(norm.start, bundle);
    endUs = parseInstantUs(norm.end, bundle);
  } else {
    dueUs = parseInstantUs(norm.at, bundle);
  }
  return dueUs >= afterUs && dueUs < beforeUs ? [makeOccurrence(ref, dueUs, endUs, null, 0)] : [];
}

function containsInstant(doc, atStr, bundle, anchors = null) {
  const norm = normalizeDescriptor(doc, bundle);
  const atUs = parseInstantUs(atStr, bundle);
  if (norm.kind === "interval") {
    return parseInstantUs(norm.start, bundle) <= atUs && atUs < parseInstantUs(norm.end, bundle);
  }
  if (atUs + 1n > MAX_EPOCH_US) throw new URTError("time_overflow", "Contains overflow");
  const occ = expandDescriptor(norm, bundle, { after: formatInstantUs(atUs), before: formatInstantUs(atUs + 1n), limit: 1, anchors });
  return occ.length > 0;
}

// ---------------- Deep Equality & CLI Execution ----------------

function deepEqual(a, b) {
  if (Object.is(a, b)) return true;
  if (a === null || b === null || typeof a !== typeof b) return false;
  if (Array.isArray(a) || Array.isArray(b)) {
    return Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((v, i) => deepEqual(v, b[i]));
  }
  if (typeof a === "object") {
    const ka = Object.keys(a).sort();
    const kb = Object.keys(b).sort();
    return ka.length === kb.length && ka.every((k, i) => k === kb[i] && deepEqual(a[k], b[k]));
  }
  return false;
}

function loadTzifBundle(bundlePath, expectedSha = null) {
  const rawBytes = fs.readFileSync(bundlePath);
  const actualSha = sha256Hex(rawBytes);
  if (expectedSha && actualSha !== expectedSha) {
    throw new URTError("tzif_bundle_mismatch", `TZif bundle SHA ${actualSha} != ${expectedSha}`);
  }
  const bundle = JSON.parse(rawBytes.toString("utf8"));
  if (!bundle || bundle.schema !== TZIF_BUNDLE_SCHEMA || typeof bundle.iana !== "string" || !bundle.zones) {
    throw new URTError("invalid_tzif_bundle", "Malformed urt.tzif-bundle/v1");
  }
  const zones = new Map();
  for (const [tzid, entry] of Object.entries(bundle.zones)) {
    const buf = Buffer.from(entry.tzif_base64, "base64");
    const hex = sha256Hex(buf);
    if (hex !== entry.sha256) throw new URTError("tzif_zone_mismatch", `Zone ${tzid} hash mismatch`);
    zones.set(tzid, { sha256: hex, parsed: parseTzifBuffer(buf) });
  }
  return { iana: bundle.iana, tzdata: String(bundle.tzdata || ""), sha256: actualSha, zones };
}

function runConformance(manifestPath, bundlePath) {
  const manifestBytes = fs.readFileSync(manifestPath);
  const manifestSha = sha256Hex(manifestBytes);
  const manifest = JSON.parse(manifestBytes.toString("utf8"));
  if (!manifest || manifest.schema !== CONFORMANCE_SUITE_SCHEMA) {
    throw new URTError("invalid_conformance_manifest", "Expected urt.conformance-suite/v1");
  }
  const bundle = loadTzifBundle(bundlePath, manifest.specification?.tzif_bundle_sha256 || null);
  const cats = manifest.categories || {};
  const results = [];

  for (const c of cats.jcs || []) {
    try {
      const { value } = parseStrictJson(c.raw_json);
      const encoded = canonicalBytes(value);
      const utf8 = encoded.toString("utf8");
      const hex = encoded.toString("hex");
      const sha = sha256Hex(encoded);
      if (c.expect !== "ok") {
        results.push({ id: c.id, category: "jcs", passed: false, reason: `expected error ${c.expected_error}` });
      } else {
        const ok = utf8 === c.expected.jcs_utf8 && hex === c.expected.jcs_hex && sha === c.expected.sha256;
        results.push({ id: c.id, category: "jcs", passed: ok, sha256: sha, ...(ok ? {} : { reason: "JCS mismatch" }) });
      }
    } catch (err) {
      if (err instanceof URTError && c.expect === "error" && err.code === c.expected_error) {
        results.push({ id: c.id, category: "jcs", passed: true, error_code: err.code });
      } else {
        results.push({ id: c.id, category: "jcs", passed: false, reason: `unexpected error ${err?.code}: ${err?.message}` });
      }
    }
  }

  for (const c of cats.descriptor || []) {
    try {
      const norm = normalizeDescriptor(c.document, bundle);
      const encoded = canonicalBytes(norm);
      const utf8 = encoded.toString("utf8");
      const hex = encoded.toString("hex");
      const sha = sha256Hex(encoded);
      const refUri = referenceUri(norm);
      const inlUri = toUri(c.document, bundle, true);
      let ok = deepEqual(norm, c.expected.normalized) && utf8 === c.expected.jcs_utf8 && hex === c.expected.jcs_hex && sha === c.expected.sha256 && refUri === c.expected.reference_uri && inlUri === c.expected.inline_uri;
      let reason = ok ? null : "descriptor/JCS/URI mismatch";
      if (ok && c.expand) {
        const occ = expandDescriptor(c.document, bundle, c.expand);
        if (!deepEqual(occ, c.expand.expected_occurrences)) {
          ok = false;
          reason = `occurrences mismatch: got ${JSON.stringify(occ)}`;
        }
      }
      if (ok && c.contains) {
        for (const p of c.contains) {
          if (containsInstant(c.document, p.at, bundle, p.anchors || null) !== p.expected) {
            ok = false;
            reason = `contains(${p.at}) mismatch`;
            break;
          }
        }
      }
      results.push({ id: c.id, category: "descriptor", passed: ok, sha256: sha, ...(reason ? { reason } : {}) });
    } catch (err) {
      results.push({ id: c.id, category: "descriptor", passed: false, reason: `${err?.code}: ${err?.message}` });
    }
  }

  for (const c of cats.uri || []) {
    try {
      const doc = parseUri(c.uri, bundle, c.registry || null);
      const sha = digestValue(doc);
      const refUri = referenceUri(doc);
      const inlUri = toUri(doc, bundle, true);
      if (c.expect !== "ok") {
        results.push({ id: c.id, category: "uri", passed: false, reason: `expected error ${c.expected_error}` });
      } else {
        const ok = deepEqual(doc, c.expected.normalized) && sha === c.expected.sha256 && refUri === c.expected.reference_uri && inlUri === c.expected.inline_uri;
        results.push({ id: c.id, category: "uri", passed: ok, sha256: sha, ...(ok ? {} : { reason: "URI roundtrip mismatch" }) });
      }
    } catch (err) {
      if (err instanceof URTError && c.expect === "error" && err.code === c.expected_error) {
        results.push({ id: c.id, category: "uri", passed: true, error_code: err.code });
      } else {
        results.push({ id: c.id, category: "uri", passed: false, reason: `unexpected error ${err?.code}: ${err?.message}` });
      }
    }
  }

  for (const c of cats.error || []) {
    try {
      let doc, lexicalFloats = null;
      if (typeof c.raw_json === "string") {
        ({ value: doc, lexicalFloats } = parseStrictJson(c.raw_json));
      } else {
        doc = c.document;
      }
      if (c.expand) {
        expandDescriptor(doc, bundle, c.expand, lexicalFloats);
      } else {
        normalizeDescriptor(doc, bundle, lexicalFloats);
      }
      results.push({ id: c.id, category: "error", passed: false, reason: `expected error ${c.expected_error} but succeeded` });
    } catch (err) {
      if (err instanceof URTError && err.code === c.expected_error) {
        results.push({ id: c.id, category: "error", passed: true, error_code: err.code });
      } else {
        results.push({ id: c.id, category: "error", passed: false, reason: `expected ${c.expected_error}, got ${err?.code}: ${err?.message}` });
      }
    }
  }

  const failures = results.filter((r) => !r.passed);
  return {
    schema: CONFORMANCE_REPORT_SCHEMA,
    runner: {
      name: "uritime-urt-nodejs-independent",
      language: "javascript",
      version: process.version,
    },
    profile: manifest.profile || "urt/v1",
    manifest_version: manifest.version,
    manifest_sha256: manifestSha,
    tzif_bundle_sha256: bundle.sha256,
    iana: bundle.iana,
    toolchain: {
      node: process.version,
      v8: process.versions.v8,
      tzdata_bundle: bundle.tzdata,
    },
    total_cases: results.length,
    passed_cases: results.length - failures.length,
    failed_cases: failures.length,
    passed: failures.length === 0,
    results,
    failures,
    non_claims: {
      goal_execution: "not_applicable",
      autodo_store: "not_used",
      live_model_inference: "not_run",
      external_network_effects: "none",
    },
  };
}

function parseArgs(argv) {
  let manifest = null, tzifBundle = null, output = null;
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === "--manifest") manifest = argv[++i];
    else if (argv[i] === "--tzif-bundle") tzifBundle = argv[++i];
    else if (argv[i] === "--output") output = argv[++i];
  }
  if (!manifest || !tzifBundle) {
    throw new URTError("invalid_args", "Usage: node tools/urt_conformance_runner.mjs --manifest <path> --tzif-bundle <path> [--output <path>]");
  }
  return { manifest, tzifBundle, output };
}

try {
  const args = parseArgs(process.argv.slice(2));
  const report = runConformance(args.manifest, args.tzifBundle);
  const text = JSON.stringify(report, null, 2) + "\n";
  if (args.output) {
    fs.writeFileSync(args.output, text, "utf8");
  }
  process.stdout.write(text);
  process.exit(report.passed ? 0 : 1);
} catch (err) {
  process.stderr.write(JSON.stringify({ schema: "urt.conformance-error/v1", error: err?.code || "runner_error", message: String(err?.message || err) }) + "\n");
  process.exit(1);
}
