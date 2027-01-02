// Direk: de DaisySP-objecten van Electrosmith als nodes. Zie EngineDaisySP.h.
//
// Alleen met -DDIREK_DAISYSP (en DaisySP in het include-pad); anders is dit bestand leeg.
// Dit bestand kent alleen de typen: grootte, (her)start en een sample rekenen. Het geheugen komt uit de pool van Engine, op
// het adres dat de editor koos (de editor kent de groottes uit PONG); een object wordt daar met placement-new gebouwd als het (her)start.
//
// Elke wrapper roept een setter alleen aan als zijn ingang veranderd is (setters als Svf::SetFreq rekenen coefficienten uit),
// en een trigger-ingang reageert op de stijgende flank (van <= 0 naar > 0).
// Dat staat in set(); tick() rekent een sample. Een wrapper zonder zulke instellingen heeft alleen run().
#ifdef DIREK_DAISYSP

#include "EngineDaisySP.h"
#include "Finite.h"

#include <math.h>
#include <new>

#include "daisysp.h"

using namespace daisysp;

namespace direk {
namespace dsp {
namespace {

inline int toInt(float x, int lo, int hi) {           // afgerond en begrensd; NaN geeft lo
  if (!(x >= (float)lo)) return lo;
  if (x >= (float)hi) return hi;
  return (int)(x + 0.5f);
}
inline float within(float x, float lo, float hi) { return fminf(fmaxf(x, lo), hi); }   // grens voor een instelling waar DaisySP zelf NaN of oneindig van maakt
inline bool on(float x) { return x > 0.0f; }

// Lagere samplerate (setRate): DaisySP kent alleen de samplerate van Init(), en die wist ook de toestand. Een frequentie telt daar als
// frequentie / samplerate en een tijd als tijd x samplerate, dus frequentie x gUp en tijd x gRate geven hetzelfde als een andere
// samplerate. Bij 1 verandert het vermenigvuldigen niets. Vaste tijden binnen DaisySP schuiven niet mee (zie DESIGN.md).
float gRate = 1.0f, gUp = 1.0f;
float gLog = 0.0f;                                   // log2(gUp)
uint32_t gId = 0x8000u;                              // de samplerate als nummer van 16 bits

// onthoudt de laatst gebruikte waarde van N ingangen; chg() is true bij de eerste keer na init en bij elke verandering
// (de onderste 16 bits van fresh; de bovenste 16: voor welke samplerate het object staat ingesteld, zie tune())
struct Fresh { uint32_t fresh; };
template <int N>
struct Cache : Fresh {
  float c[N];
  void clear() { fresh = 0xFFFFFFFFu; for (int i = 0; i < N; i++) c[i] = 0.0f; }
  bool chg(const float* in, int k) {
    if (!(fresh & (1u << k)) && c[k] == in[k]) return false;
    c[k] = in[k];
    fresh &= ~(1u << k);
    return true;
  }
};

struct Edge {                                        // stijgende flank
  float prev;
  bool rise(float x) { bool r = on(x) && !on(prev); prev = x; return r; }
};

// ---- synthese ----------------------------------------------------------------------------------------------------
// Een sinus zonder keuze van de golfvorm: in onze fork staat die in de header, zodat hij in de bloklus past. De gewone DaisySP heeft hem niet
template <class O> inline auto sineOf(O& o, int) -> decltype(o.ProcessSine()) { return o.ProcessSine(); }
template <class O> inline float sineOf(O& o, long) { return o.Process(); }
struct WOsc : Cache<4> {
  Oscillator o; Edge e;
  static const uint32_t kRate = 1u << 0;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0xFu;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetAmp(in[1]);
    if (chg(in, 2)) o.SetWaveform((uint8_t)toInt(in[2], 0, Oscillator::WAVE_LAST - 1));
    if (chg(in, 3)) o.SetPw(in[3]);
  }
  void tick(const float* in, float* out) {
    if (e.rise(in[4])) o.Reset();
    out[0] = c[2] >= 0.5f ? o.Process() : sineOf(o, 0);          // c[2]: wave, zoals toInt() in set() hem leest (NaN is ook sine)
  }
};

struct WFm2 : Cache<3> {
  Fm2 o;
  static const uint32_t kRate = 1u << 0 | 1u << 2;
  void init(float sr, Buf) {
    o.Init(sr); clear();
    // DaisySP: na Init() op 440 Hz en ratio 2 (de standaard) blijven de oscillatoren op 100 Hz staan tot er iets verandert
    o.SetRatio(3.0f); o.Process(); o.Reset();
  }
  static const uint32_t kSet = 0x7u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFrequency(in[0] * gUp);
    if (chg(in, 1)) o.SetRatio(in[1]);
    if (chg(in, 2)) o.SetIndex(in[2] * gUp);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WFormant : Cache<3> {
  FormantOscillator o;
  static const uint32_t kRate = 1u << 0 | 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x7u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetCarrierFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetFormantFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetPhaseShift(in[2]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

// DaisySP rekent de sterktes hier alleen opnieuw uit als een instelling in een keer genoeg verandert (1e-6), en onthoudt ook kleinere stapjes als
// gedaan. Iets wat langzaam verloopt telt dan nooit. Daarom: een sterkte gaat pas door als hij ver genoeg is van de laatst doorgegeven waarde, en freq
// (die altijd doorgaat, voor de toonhoogte) laat na elke 0,05 Hz opnieuw rekenen: daarvoor wisselt de eerste harmonische heen en weer.
struct WHarm : Cache<10> {
  HarmonicOscillator<8> o;
  static const uint32_t kRate = 1u << 0;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x3FFu;
  void set(const float* in) {
    if ((fresh & 1u) || c[0] != in[0]) {               // c[0]: de freq waarvoor de sterktes zijn uitgerekend
      o.SetFreq(in[0] * gUp);
      if ((fresh & 1u) || !(fabsf(in[0] - c[0]) <= 0.05f)) { chg(in, 0); o.SetFirstHarmIdx(65); fresh |= 2u; }
    }
    if (chg(in, 1)) o.SetFirstHarmIdx(toInt(in[1], 1, 64));
    for (int k = 0; k < 8; k++)
      if (((fresh >> (2 + k)) & 1u) || !(fabsf(in[2 + k] - c[2 + k]) <= 1e-6f)) { chg(in, 2 + k); o.SetSingleAmp(in[2 + k], k); }
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WOscBank : Cache<9> {
  OscillatorBank o;
  static const uint32_t kRate = 1u << 0;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x1FFu;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetGain(in[1]);
    for (int k = 0; k < 7; k++)
      if (chg(in, 2 + k)) o.SetSingleAmp(in[2 + k], k);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WVarSaw : Cache<3> {
  VariableSawOscillator o;
  static const uint32_t kRate = 1u << 0 | 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x7u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetPW(in[1]);
    if (chg(in, 2)) o.SetWaveshape(in[2]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WVarShape : Cache<5> {
  VariableShapeOscillator o;
  static const uint32_t kRate = 1u << 0 | 1u << 1 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x1Fu;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetPW(in[1]);
    if (chg(in, 2)) o.SetWaveshape(in[2]);
    if (chg(in, 3)) o.SetSyncFreq(in[3] * gUp);
    if (chg(in, 4)) o.SetSync(in[4] != 0.0f);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WVosim : Cache<4> {
  VosimOscillator o;
  static const uint32_t kRate = 1u << 0 | 1u << 1 | 1u << 2;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0xFu;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetForm1Freq(in[1] * gUp);
    if (chg(in, 2)) o.SetForm2Freq(in[2] * gUp);
    if (chg(in, 3)) o.SetShape(in[3]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WZosc : Cache<4> {
  ZOscillator o;
  static const uint32_t kRate = 1u << 0 | 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0xFu;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetFormantFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetShape(in[2]);
    if (chg(in, 3)) o.SetMode(in[3]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WGrainlet : Cache<4> {
  GrainletOscillator o;
  static const uint32_t kRate = 1u << 0 | 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0xFu;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetFormantFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetShape(in[2]);
    if (chg(in, 3)) o.SetBleed(in[3]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

// ---- envelopes en besturing ---------------------------------------------------------------------------------------
struct WAdsr : Cache<5> {
  Adsr o;
  static const uint32_t kRate = 1u << 1 | 1u << 2 | 1u << 4;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x1Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetAttackTime(in[1] * gRate);
    if (chg(in, 2)) o.SetDecayTime(in[2] * gRate);
    if (chg(in, 3)) o.SetSustainLevel(in[3]);
    if (chg(in, 4)) o.SetReleaseTime(in[4] * gRate);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(on(in[0]));
  }
};

struct WAdEnv : Cache<6> {
  AdEnv o; Edge e;
  static const uint32_t kRate = 1u << 1 | 1u << 2;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0x3Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetTime(ADENV_SEG_ATTACK, in[1] * gRate);
    if (chg(in, 2)) o.SetTime(ADENV_SEG_DECAY, in[2] * gRate);
    if (chg(in, 3)) o.SetCurve(within(in[3], -90.0f, 90.0f));      // verder wordt zijn exp() oneindig
    if (chg(in, 4)) o.SetMin(in[4]);
    if (chg(in, 5)) o.SetMax(in[5]);
  }
  void tick(const float* in, float* out) {
    if (e.rise(in[0])) o.Trigger();
    out[0] = o.Process();
  }
};

struct WMetro : Cache<1> {
  Metro o;
  static const uint32_t kRate = 1u << 0;
  void init(float sr, Buf) { o.Init(2.0f, sr); clear(); }
  static const uint32_t kSet = 0x1u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process() ? 1.0f : 0.0f;
  }
};

struct WMaytrig {
  Maytrig o; Edge e; bool pass;
  void init(float, Buf) { e.prev = 0.0f; pass = false; }
  void run(const float* in, float* out) {
    if (e.rise(in[0])) pass = o.Process(in[1]) != 0.0f;   // de beslissing geldt voor deze hele gate
    out[0] = (pass && on(in[0])) ? in[0] : 0.0f;
  }
};

struct WSampleHold {
  SampleHold o;
  void init(float, Buf) {}
  void run(const float* in, float* out) {
    out[0] = o.Process(on(in[0]), in[1], in[2] >= 0.5f ? SampleHold::MODE_TRACK_HOLD : SampleHold::MODE_SAMPLE_HOLD);
  }
};

struct WSmoothRand : Cache<1> {
  SmoothRandomGenerator o;
  static const uint32_t kRate = 1u << 0;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x1u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

// ---- drums: [trig, freq, ...] -----------------------------------------------------------------------------------------
// De uitsterftijd van drums, resonator en modal staat in DaisySP (deels) vast in samples: bij een lagere samplerate gaat de
// decay-ingang zoveel omlaag dat hij in seconden gelijk blijft. Met sustain is decay een volume, dan niet.
constexpr float kModalDecay = 6.0f / 79.7f;           // resonator: q = 500 x 2^(damping x 79.7 / 6)
inline float decayShift(const ModalVoice&) { return kModalDecay; }
inline float decayShift(const StringVoice&) { return 0.0f; }   // een snaar sterft per trilling uit
inline float lessSquare(float x, float d) {           // synthbd kwadrateert de ingang: zo komt er x^2 - d uit
  if (gRate == 1.0f) return x;
  x = fminf(fmaxf(x, 0.0f), 1.0f);
  return sqrtf(fmaxf(x * x - d, 0.0f));
}

struct WBassDrum : Cache<8> {
  AnalogBassDrum o; Edge e;
  static const uint32_t kRate = 1u << 1 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0xFEu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetTone(in[2]);
    if (chg(in, 3) | chg(in, 7)) o.SetDecay(in[7] != 0.0f ? in[3] : in[3] - 1.5f * gLog);
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetAttackFmAmount(in[5]);
    if (chg(in, 6)) o.SetSelfFmAmount(in[6]);
    o.SetSustain(in[7] != 0.0f);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(e.rise(in[0]));
  }
};

struct WSnare : Cache<7> {
  AnalogSnareDrum o; Edge e;
  static const uint32_t kRate = 1u << 1 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0x7Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetTone(in[2]);
    if (chg(in, 3) | chg(in, 6)) o.SetDecay(within(in[6] != 0.0f ? in[3] : in[3] - gLog * 12.0f / (50.0f + 10.0f * fminf(fmaxf(in[5], 0.0f), 1.0f)), -2.0f, 1e6f));   // onder -2 groeit de ruis in plaats van uit te doven
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetSnappy(in[5]);
    o.SetSustain(in[6] != 0.0f);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(e.rise(in[0]));
  }
};

struct WSynthBd : Cache<9> {
  SyntheticBassDrum o; Edge e;
  static const uint32_t kRate = 1u << 1 | 1u << 3 | 1u << 7;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0x1FEu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetTone(in[2]);
    if (chg(in, 3) | chg(in, 8)) o.SetDecay(in[8] != 0.0f ? in[3] : lessSquare(in[3], gLog * 0.2f));
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetDirtiness(in[5]);
    if (chg(in, 6)) o.SetFmEnvelopeAmount(in[6]);
    if (chg(in, 7)) o.SetFmEnvelopeDecay(lessSquare(in[7], (0.25f + in[7] * in[7]) * (1.0f - gRate)));
    o.SetSustain(in[8] != 0.0f);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(e.rise(in[0]));
  }
};

struct WSynthSd : Cache<7> {
  SyntheticSnareDrum o; Edge e;
  static const uint32_t kRate = 1u << 1 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0x7Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetFmAmount(in[2]);
    if (chg(in, 3) | chg(in, 6)) o.SetDecay(in[6] != 0.0f ? in[3] : in[3] - 0.2f * gLog);
    if (chg(in, 4)) o.SetAccent(in[4]);
    if (chg(in, 5)) o.SetSnappy(in[5]);
    o.SetSustain(in[6] != 0.0f);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(e.rise(in[0]));
  }
};

template <class H>
struct WHat : Cache<7> {
  H o; Edge e;
  static const uint32_t kRate = 1u << 1 | 1u << 2 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); this->clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0x7Eu;
  void set(const float* in) {
    if (this->chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (this->chg(in, 2)) o.SetTone(in[2] + gLog * (1.0f / 6.0f));
    if (this->chg(in, 3)) o.SetDecay(in[3] - gLog * (1.0f / (7.0f * 1.7f)));
    if (this->chg(in, 4)) o.SetAccent(in[4]);
    if (this->chg(in, 5)) o.SetNoisiness(in[5]);
    if (this->chg(in, 6)) o.SetSustain(in[6] != 0.0f);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(e.rise(in[0]));
  }
};
typedef WHat<HiHat<SquareNoise, LinearVCA, true> > WHiHat;
typedef WHat<HiHat<RingModNoise, SwingVCA, true> > WHiHatRing;

// ---- effecten: [in, ...] --------------------------------------------------------------------------------------------
struct WAutowah : Cache<4> {
  Autowah o;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0xEu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetWah(in[1]);
    if (chg(in, 2)) o.SetLevel(in[2]);
    if (chg(in, 3)) o.SetDryWet(in[3]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

// delay-ingang van chorus/flanger (0..1 = 0,1 ms .. 0,1 + ms): zoveel lager dat de tijd gelijk blijft
inline float delayPart(float x, float ms) { return gRate == 1.0f ? x : ((0.1f + x * ms) * gRate - 0.1f) / ms; }
// downsample-ingang van decimator: DaisySP houdt een sample floor(96 x^2) + 1 samples vast
inline float holdPart(float x) {
  if (gRate == 1.0f) return x;
  const float h = floorf((floorf(x * x * 96.0f) + 1.0f) * gRate + 0.5f);
  return h > 1.0f ? sqrtf((h - 0.5f) / 96.0f) : 0.0f;
}
struct WChorus : Cache<6> {
  Chorus o;
  float d0;                                          // de delay waarbij depth gezet is: DaisySP rekent de diepte daarmee uit
  static const uint32_t kRate = 1u << 1 | 1u << 2 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); clear(); d0 = 0.75f; }
  static const uint32_t kSet = 0x3Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetLfoFreq(in[1] * gUp);
    if (chg(in, 2)) {
      o.SetDelay(delayPart(d0, 7.9f));
      o.SetLfoDepth(in[2]);
      fresh |= 1u << 3;
    }
    if (chg(in, 3)) { o.SetDelay(delayPart(in[3], 7.9f)); d0 = in[3]; }
    if (chg(in, 4)) o.SetFeedback(in[4]);
    if (chg(in, 5)) o.SetPan(0.5f - 0.5f * in[5], 0.5f + 0.5f * in[5]);
  }
  void tick(const float* in, float* out) {
    o.Process(in[0]);
    out[0] = o.GetLeft();
    out[1] = o.GetRight();
  }
};

struct WDecimator : Cache<4> {
  Decimator o;
  static const uint32_t kRate = 1u << 1;
  void init(float, Buf) { o.Init(); clear(); }
  static const uint32_t kSet = 0xEu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetDownsampleFactor(holdPart(in[1]));
    if (chg(in, 2)) o.SetBitcrushFactor(in[2]);
    if (chg(in, 3)) o.SetSmoothCrushing(in[3] != 0.0f);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WFlanger : Cache<5> {
  Flanger o;
  float d0;                                          // de delay waarbij depth gezet is: DaisySP rekent de diepte daarmee uit
  static const uint32_t kRate = 1u << 1 | 1u << 2 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); clear(); d0 = 0.75f; }
  static const uint32_t kSet = 0x1Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetLfoFreq(in[1] * gUp);
    if (chg(in, 2)) {
      o.SetDelay(delayPart(d0, 6.9f));
      o.SetLfoDepth(in[2]);
      fresh |= 1u << 3;
    }
    if (chg(in, 3)) { o.SetDelay(delayPart(in[3], 6.9f)); d0 = in[3]; }
    if (chg(in, 4)) o.SetFeedback(in[4]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WOverdrive : Cache<2> {
  Overdrive o;
  void init(float, Buf) { o.Init(); clear(); }
  static const uint32_t kSet = 0x2u;
  void set(const float* in) {
    if (chg(in, 1)) o.SetDrive(in[1]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WPhaser : Cache<6> {
  Phaser o;
  static const uint32_t kRate = 1u << 1 | 1u << 3;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x3Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetLfoFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetLfoDepth(in[2]);
    if (chg(in, 3)) o.SetFreq(in[3] * gUp + 30.0f * (gUp - 1.0f));
    if (chg(in, 4)) o.SetFeedback(in[4]);
    if (chg(in, 5)) o.SetPoles(toInt(in[5], 1, 8));
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WPitchShift : Cache<4> {
  PitchShifter o;
  static const uint32_t kRate = 1u << 2;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0xEu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetTransposition(within(in[1], -72.0f, 72.0f));   // tot 6 octaven: daarboven springt zijn fase meer dan een ronde per sample
    if (chg(in, 2)) o.SetDelSize((uint32_t)toInt(in[2] * gRate, 64, 16384));
    if (chg(in, 3)) o.SetFun(in[3]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WSrr : Cache<2> {
  SampleRateReducer o;
  static const uint32_t kRate = 1u << 1;
  void init(float, Buf) { o.Init(); clear(); }
  static const uint32_t kSet = 0x2u;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WTremolo : Cache<4> {
  Tremolo o;
  static const uint32_t kRate = 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0xEu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetDepth(in[2]);
    if (chg(in, 3)) o.SetWaveform(toInt(in[3], 0, Oscillator::WAVE_LAST - 1));
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WWavefolder : Cache<3> {
  Wavefolder o;
  void init(float, Buf) { o.Init(); clear(); }
  static const uint32_t kSet = 0x6u;
  void set(const float* in) {
    if (chg(in, 1)) o.SetGain(in[1]);
    if (chg(in, 2)) o.SetOffset(in[2]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

// ---- filters ------------------------------------------------------------------------------------------------------
struct WSvf : Cache<4> {
  Svf o;
  static const uint32_t kRate = 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0xEu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetRes(in[2]);
    if (chg(in, 3)) o.SetDrive(in[3]);
  }
  void tick(const float* in, float* out) {
    o.Process(in[0]);
    out[0] = o.Low(); out[1] = o.High(); out[2] = o.Band(); out[3] = o.Notch(); out[4] = o.Peak();
  }
};

struct WLadder : Cache<6> {
  LadderFilter o;
  static const uint32_t kRate = 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x3Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetRes(in[2]);
    if (chg(in, 3)) o.SetFilterMode((LadderFilter::FilterMode)toInt(in[3], 0, 5));
    if (chg(in, 4)) o.SetInputDrive(in[4]);
    if (chg(in, 5)) o.SetPassbandGain(in[5]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WOnePole : Cache<3> {
  OnePole o; float invSr;
  static const uint32_t kRate = 1u << 1;
  void init(float sr, Buf) { o.Init(); clear(); invSr = 1.0f / sr; }
  static const uint32_t kSet = 0x6u;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFrequency(fmaxf(in[1], 0.0f) * gUp * invSr);
    if (chg(in, 2)) o.SetFilterMode(in[2] >= 0.5f ? OnePole::FILTER_MODE_HIGH_PASS : OnePole::FILTER_MODE_LOW_PASS);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WSoap : Cache<3> {
  Soap o;
  static const uint32_t kRate = 1u << 1 | 1u << 2;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x6u;
  void set(const float* in) {
    if (chg(in, 1)) o.SetCenterFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetFilterBandwidth(in[2] * gUp);
  }
  void tick(const float* in, float* out) {
    o.Process(in[0]);
    out[0] = o.Bandpass(); out[1] = o.Bandreject();
  }
};

struct WDcBlock {
  DcBlock o;
  void init(float sr, Buf) { o.Init(sr); }
  void run(const float* in, float* out) { out[0] = o.Process(in[0]); }
};

// ---- ruis ---------------------------------------------------------------------------------------------------------
struct WClockedNoise : Cache<1> {
  ClockedNoise o; Edge e;
  static const uint32_t kRate = 1u << 0;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0x1u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
  }
  void tick(const float* in, float* out) {
    if (e.rise(in[1])) o.Sync();
    out[0] = o.Process();
  }
};

struct WDust : Cache<1> {
  Dust o;
  static const uint32_t kRate = 1u << 0;
  void init(float, Buf) { o.Init(); clear(); }
  static const uint32_t kSet = 0x1u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetDensity(in[0] * gUp);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WFractal : Cache<2> {
  FractalRandomGenerator<ClockedNoise, 5> o;
  static const uint32_t kRate = 1u << 0;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x3u;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetColor(in[1]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process();
  }
};

struct WParticle : Cache<6> {
  Particle o; Edge e;
  static const uint32_t kRate = 1u << 0 | 1u << 3 | 1u << 4;
  void init(float sr, Buf) { o.Init(sr); clear(); e.prev = 0.0f; }
  static const uint32_t kSet = 0x3Fu;
  void set(const float* in) {
    if (chg(in, 0)) o.SetFreq(in[0] * gUp);
    if (chg(in, 1)) o.SetResonance(in[1]);
    if (chg(in, 2)) o.SetRandomFreq(in[2]);
    if (chg(in, 3)) o.SetDensity(in[3] * gUp);
    if (chg(in, 4)) o.SetGain(in[4] * gRate);
    if (chg(in, 5)) o.SetSpread(in[5]);
  }
  void tick(const float* in, float* out) {
    o.SetSync(e.rise(in[6]));
    out[0] = o.Process();
    out[1] = o.GetNoise();
  }
};

// ---- physical modeling --------------------------------------------------------------------------------------------
struct WString : Cache<5> {
  String o;
  static const uint32_t kRate = 1u << 1;
  void init(float sr, Buf) { o.Init(sr); clear(); }
  static const uint32_t kSet = 0x1Eu;
  void set(const float* in) {
    if (chg(in, 1)) o.SetFreq(in[1] * gUp);
    if (chg(in, 2)) o.SetNonLinearity(in[2]);
    if (chg(in, 3)) o.SetBrightness(in[3]);
    if (chg(in, 4)) o.SetDamping(in[4]);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

struct WDrip : Cache<2> {
  Drip o; Edge e; float sr;
  void init(float s, Buf) { sr = s; clear(); e.prev = 0.0f; o.Init(sr, 0.01f); }
  static const uint32_t kSet = 0x2u;
  void set(const float* in) {
    if (chg(in, 1)) o.Init(sr, fmaxf(in[1], 0.0001f));   // dettack is een init-parameter
  }
  void tick(const float* in, float* out) {
    if (e.rise(in[0])) o.Init(sr * gRate, fmaxf(in[1], 0.0001f));   // een nieuwe druppel begint in DaisySP ook met Init
    out[0] = o.Process(false);
  }
};

template <class V>
struct WVoice : Cache<7> {                          // ModalVoice / StringVoice: [trig, freq, accent, structure, brightness, damping, sustain]
  V o; Edge e;
  static const uint32_t kRate = 1u << 1 | 1u << 5;
  void init(float sr, Buf) { o.Init(sr); this->clear(); e.prev = 0.0f; }
  void run(const float* in, float* out) {
    if (this->chg(in, 1)) o.SetFreq(fmaxf(in[1], 0.0f) * gUp);   // onder 0 worden de filters van modal instabiel
    if (this->chg(in, 2)) o.SetAccent(in[2]);
    if (this->chg(in, 3)) o.SetStructure(in[3]);
    if (this->chg(in, 4)) o.SetBrightness(in[4]);
    if (this->chg(in, 5)) o.SetDamping(in[5] - gLog * decayShift(o));
    if (this->chg(in, 6)) o.SetSustain(in[6] != 0.0f);
    out[0] = o.Process(e.rise(in[0]));
    out[1] = o.GetAux();
  }
};
typedef WVoice<ModalVoice> WModal;
typedef WVoice<StringVoice> WStringVoice;

struct WResonator : Cache<6> {
  Resonator o; float sr;
  static const uint32_t kRate = 1u << 1 | 1u << 4;
  void init(float s, Buf) { sr = s; clear(); o.Init(0.5f, 24, sr); }
  static const uint32_t kSet = 0x3Eu;
  void set(const float* in) {
    if (chg(in, 5)) {                                // position is een init-parameter: opnieuw beginnen, alle setters opnieuw
      o.Init(fminf(fmaxf(in[5], 0.0f), 1.0f), 24, sr);
      fresh = 0xFFFFFFFFu & ~(1u << 5);
    }
    if (chg(in, 1)) o.SetFreq(fmaxf(in[1], 0.0f) * gUp);          // zie WVoice
    if (chg(in, 2)) o.SetStructure(in[2]);
    if (chg(in, 3)) o.SetBrightness(in[3]);
    if (chg(in, 4)) o.SetDamping(in[4] - gLog * kModalDecay);
  }
  void tick(const float* in, float* out) {
    out[0] = o.Process(in[0]);
  }
};

// ---- tijd en samples ----------------------------------------------------------------------------------------------
// delay: dezelfde rekenregels als DaisySP DelayLine<float, 96000> (SetDelay(float), Read, Write), maar met een eigen lijn, zodat
// lezen en schrijven ook los kunnen (delay.rd en delay.wr, een delay in een lus): rp telt de gelezen samples die nog niet geschreven
// zijn, en lezen gebeurt waar de schrijfpositie dan zou staan. Per sample (rp 0 -> 1 -> 0) is dat precies Read() en dan Write();
// per blok (eerst n keer lezen, dan n keer schrijven) hetzelfde zolang de vertraging minstens n is (process() zorgt daarvoor).
static const uint32_t kDelayMax = 96000;             // 2 s bij 48 kHz; 384 kB per instantie
inline float delayClamp(float t) { return t >= 1.0f ? (t <= (float)(kDelayMax - 1) ? t : (float)(kDelayMax - 1)) : 1.0f; }
struct WDelay : Cache<2> {
  static const uint32_t kRate = 0;                   // eigen tune()
  float frac;
  uint32_t wp, d, rp;
  float slew;                                        // andere samplerate: zoveel per sample schuift de vertraging naar zijn nieuwe lengte
  float line[kDelayMax];
  void init(float, Buf) {
    for (uint32_t i = 0; i < kDelayMax; i++) line[i] = 0.0f;
    wp = 0; d = 1; frac = 0.0f; rp = 0; slew = 0.0f;
    clear();
  }
  void setTime(float t) {
    t = delayClamp(t * gRate);
    slew = 0.0f;
    const int32_t i = (int32_t)t;
    frac = t - (float)i;
    d = (uint32_t)i;
  }
  // Andere samplerate: dezelfde tijd is een ander aantal samples, maar wat al in de lijn staat is nog met de oude samplerate geschreven.
  // De vertraging schuift daarom in precies een vertragingstijd naar zijn nieuwe lengte: zo klinkt de oude inhoud op toon en blijft
  // de echo in de maat. Een heel korte vertraging springt.
  void tune() {
    if (fresh & 2u) return;                          // nog geen time gezet
    const float t = delayClamp(c[1] * gRate);
    if (t < 2.0f * DIREK_BLOCK_MAX) { setTime(c[1]); return; }
    slew = (t - ((float)d + frac)) / t;
  }
  void shift() {
    frac += slew;
    if (frac < 0.0f) { frac += 1.0f; d--; }
    else if (frac >= 1.0f) { frac -= 1.0f; d++; }
    const float t = delayClamp(c[1] * gRate), left = t - ((float)d + frac);
    if (slew < 0.0f ? left >= 0.0f : left <= 0.0f) setTime(c[1]);
  }
  float read() const {
    const uint32_t p = wp + kDelayMax - rp;
    const float a = line[(p + d) % kDelayMax];
    const float b = line[(p + d + 1) % kDelayMax];
    return a + (b - a) * frac;
  }
  void write(float x) {
    line[wp] = finiteOr(x, 0.0f);
    wp = wp ? wp - 1 : kDelayMax - 1;
    if (rp) rp--;
  }
  // een blok schrijven: x (in het snelle geheugen) eerst nakijken, want de lijn teruglezen uit de SDRAM is duur
  void writeBlock(const float* x, uint32_t n) {
    float tmp[DIREK_BLOCK_MAX];
    x = finiteIn(x, n, tmp);
    for (uint32_t s = 0; s < n; s++) { line[wp] = x[s]; wp = wp ? wp - 1 : kDelayMax - 1; }
    rp = rp > n ? rp - n : 0;
  }
  // een blok (processBlock): zelfde rekenregels als run() per sample. Een vaste time wordt een keer bekeken; lezen loopt met een
  // index die per sample een terugtelt (geen deling per sample)
  void runBlock(const float* const* in, const uint32_t* step, float* out, float* ob, uint32_t n) {
    const float *x = in[0], *t = in[1], *fb = in[2];
    const uint32_t sx = step[0], st = step[1], sf = step[2];
    if (!st) { const float tt[2] = {0.0f, *t}; if (chg(tt, 1)) setTime(*t); }   // c[1] = time, zoals chg(in, 1) in run()
    float y = 0.0f;
    if (!st && slew == 0.0f && d >= n) {             // dit blok leest niets terug van wat het schrijft: eerst alles lezen
      float buf[DIREK_BLOCK_MAX], dummy;
      readBlock(*t, &dummy, buf, n);
      y = buf[n - 1];
      if (ob) for (uint32_t s = 0; s < n; s++) ob[s] = buf[s];
      for (uint32_t s = 0; s < n; s++) { buf[s] = *x + *fb * buf[s]; x += sx; fb += sf; }
      writeBlock(buf, n);
      out[0] = y;
      return;
    }
    for (uint32_t s = 0; s < n; s++) {
      if (st) { const float tt[2] = {0.0f, *t}; if (chg(tt, 1)) setTime(*t); t += st; }
      if (slew != 0.0f) shift();
      y = read();
      write(*x + *fb * y);
      x += sx; fb += sf;
      if (ob) ob[s] = y;
    }
    out[0] = y;
  }
  // delay.rd over een blok: n samples vooruit lezen (time is hier altijd een cel, dus vast over het blok)
  void readBlock(float t, float* out, float* ob, uint32_t n) {
    const float tt[2] = {0.0f, t};
    if (chg(tt, 1)) setTime(t);
    if (slew != 0.0f) {
      float y = 0.0f;
      for (uint32_t s = 0; s < n; s++) { if (slew != 0.0f) shift(); y = read(); rp++; if (ob) ob[s] = y; }
      out[0] = y;
      return;
    }
    uint32_t i = (wp + kDelayMax - rp + d) % kDelayMax;              // de index van read() voor de eerste sample; daarna een minder
    float y = 0.0f;
    for (uint32_t s = 0; s < n; s++) {
      const uint32_t j = i + 1 == kDelayMax ? 0 : i + 1;
      const float a = line[i], b = line[j];
      y = a + (b - a) * frac;
      if (ob) ob[s] = y;
      i = i ? i - 1 : kDelayMax - 1;
    }
    rp += n;
    out[0] = y;
  }
  void run(const float* in, float* out) {
    if (chg(in, 1)) setTime(in[1]);
    if (slew != 0.0f) shift();
    const float y = read();
    write(in[0] + in[2] * y);
    out[0] = y;
  }
};
// delay.rd: alleen lezen (ingang 0 = time); hetzelfde object als delay, dus een delay die in een lus komt houdt zijn inhoud
struct WDelayRd : WDelay {
  void run(const float* in, float* out) {
    const float t[2] = {0.0f, in[0]};
    if (chg(t, 1)) setTime(in[0]);
    if (slew != 0.0f) shift();
    out[0] = read();
    rp++;
  }
};
static_assert(sizeof(WDelayRd) == sizeof(WDelay), "delay en delay.rd delen hun object");

struct WLooper : Cache<6> {
  Looper o; Edge rec, clr; bool ok;
  void init(float, Buf b) {
    ok = b.mem && b.size > 1;
    if (ok) o.Init(b.mem, b.size);                   // wist de buffer
    clear(); rec.prev = clr.prev = 0.0f;
  }
  void run(const float* in, float* out) {
    if (!ok) { out[0] = 0.0f; return; }
    if (chg(in, 2)) o.SetMode((Looper::Mode)toInt(in[2], 0, 3));
    if (chg(in, 3)) o.SetReverse(in[3] != 0.0f);
    if (chg(in, 4)) o.SetHalfSpeed(in[4] != 0.0f);
    if (clr.rise(in[5])) o.Clear();
    if (rec.rise(in[1])) o.TrigRecord();
    out[0] = o.Process(in[0]);
  }
};

struct WGranular {
  GranularPlayer o; bool ok;
  void init(float sr, Buf b) { ok = b.mem && b.size > 1; if (ok) o.Init(b.mem, (int)b.size, sr); }
  void run(const float* in, float* out) {
    out[0] = ok ? o.Process(in[0] * gUp, in[1] + 1200.0f * gLog, fmaxf(in[2], 1.0f)) : 0.0f;
  }
};

// ---- dynamiek ----------------------------------------------------------------------------------------------------
struct WXfade : Cache<4> {
  CrossFade o;
  void init(float, Buf) { o.Init(); clear(); }
  static const uint32_t kSet = 0xCu;
  void set(const float* in) {
    if (chg(in, 2)) o.SetPos(fminf(fmaxf(in[2], 0.0f), 1.0f));
    if (chg(in, 3)) o.SetCurve((uint8_t)toInt(in[3], 0, CROSSFADE_LAST - 1));
  }
  void tick(const float* in, float* out) {
    float a = in[0], b = in[1];
    out[0] = o.Process(a, b);
  }
};

struct WLimiter {
  Limiter o;
  void init(float, Buf) { o.Init(); }
  void run(const float* in, float* out) {
    float x = in[0];
    o.ProcessBlock(&x, 1, in[1]);                   // per sample: een blok van 1
    out[0] = x;
  }
};

// ---- tabel ----------------------------------------------------------------------------------------------------------
// X(cname, wrapper): in dezelfde volgorde als in shared/nodes.json (gecontroleerd door de static_assert hieronder)
#define DIREK_DSP_LIST(X)                                                                                   \
  X(DSP_OSC, WOsc) X(DSP_FM2, WFm2) X(DSP_FORMANT, WFormant) X(DSP_HARM, WHarm) \
  X(DSP_OSCBANK, WOscBank) X(DSP_VARSAW, WVarSaw) X(DSP_VARSHAPE, WVarShape)          \
  X(DSP_VOSIM, WVosim) X(DSP_ZOSC, WZosc) X(DSP_GRAINLET, WGrainlet)                  \
  X(DSP_ADSR, WAdsr) X(DSP_ADENV, WAdEnv) X(DSP_METRO, WMetro)                         \
  X(DSP_MAYTRIG, WMaytrig) X(DSP_SAMPLEHOLD, WSampleHold) X(DSP_SMOOTHRAND, WSmoothRand) \
  X(DSP_BASSDRUM, WBassDrum) X(DSP_SNARE, WSnare) X(DSP_SYNTHBD, WSynthBd)             \
  X(DSP_SYNTHSD, WSynthSd) X(DSP_HIHAT, WHiHat) X(DSP_HIHAT_RING, WHiHatRing)          \
  X(DSP_AUTOWAH, WAutowah) X(DSP_CHORUS, WChorus) X(DSP_DECIMATOR, WDecimator)           \
  X(DSP_FLANGER, WFlanger) X(DSP_OVERDRIVE, WOverdrive) X(DSP_PHASER, WPhaser)             \
  X(DSP_PITCHSHIFT, WPitchShift) X(DSP_SRR, WSrr) X(DSP_TREMOLO, WTremolo)              \
  X(DSP_WAVEFOLDER, WWavefolder) X(DSP_SVF, WSvf) X(DSP_LADDER, WLadder)               \
  X(DSP_ONEPOLE, WOnePole) X(DSP_SOAP, WSoap) X(DSP_DCBLOCK, WDcBlock)                 \
  X(DSP_CLOCKEDNOISE, WClockedNoise) X(DSP_DUST, WDust) X(DSP_FRACTAL, WFractal)       \
  X(DSP_PARTICLE, WParticle) X(DSP_STRING, WString) X(DSP_DRIP, WDrip)                   \
  X(DSP_MODAL, WModal) X(DSP_RESONATOR, WResonator) X(DSP_STRINGVOICE, WStringVoice)     \
  X(DSP_DELAY, WDelay) X(DSP_LOOPER, WLooper) X(DSP_GRANULAR, WGranular)                \
  X(DSP_XFADE, WXfade) X(DSP_LIMITER, WLimiter) X(DSP_DELAY_RD, WDelayRd)

template <class W> void initT(void* p, float sr, Buf b) { (new (p) W())->init(sr, b); }
// kRate van een wrapper (de ingangen die van de samplerate afhangen), of 0 als hij die niet heeft
template <class W> constexpr auto rateMask(int) -> decltype(uint32_t(W::kRate)) { return W::kRate; }
template <class W> constexpr uint32_t rateMask(long) { return 0; }
// Een wrapper heeft set() (instellingen, alleen wat veranderd is) en tick() (een sample), of alleen run(). kSet: de ingangen van set().
template <class W> auto runW(W& w, const float* in, float* out, int) -> decltype(w.set(in)) { w.set(in); w.tick(in, out); }
template <class W> void runW(W& w, const float* in, float* out, long) { w.run(in, out); }
template <class W> __attribute__((noinline)) void runT(void* p, const float* in, float* out) { runW(*static_cast<W*>(p), in, out, 0); }

// Een blok, per type vertaald. Sample 0 gaat door run(); staan alle instellingen het hele blok stil (stap 0), dan is daarna alleen tick() nog nodig.
// Zo staat set() maar een keer per type in de code.
template <class W> constexpr auto settings(int) -> decltype(uint32_t(W::kSet)) { return W::kSet; }
template <class W> constexpr uint32_t settings(long) { return 0; }
template <class W> auto tickW(W& w, const float* in, float* out, int) -> decltype(w.tick(in, out)) { w.tick(in, out); }
template <class W> void tickW(W& w, const float* in, float* out, long) { w.run(in, out); }
template <int NOUT> inline void keep(const float* out, float* ob, uint32_t s) {
  if (ob) for (int k = 0; k < NOUT; k++) ob[k * DIREK_BLOCK_MAX + s] = out[k];
}
// De rest van een blok (vanaf sample 1) met een instelling die beweegt: een lus voor alle typen (behalve ownMove), want hier telt vooral het rekenen zelf.
void blockRun(void (*run)(void*, const float*, float*), void* p, int nin, int nout, const float* const* in, const uint32_t* step, float* out, float* ob, uint32_t n) {
  const float* q[DIREK_DSP_MAXIN];
  float x[DIREK_DSP_MAXIN];
  for (int k = 0; k < nin; k++) q[k] = in[k];
  for (uint32_t s = 1; s < n; s++) {
    for (int k = 0; k < nin; k++) { q[k] += step[k]; x[k] = *q[k]; }
    run(p, x, out);
    if (ob) for (int k = 0; k < nout; k++) ob[k * DIREK_BLOCK_MAX + s] = out[k];
  }
}
// Typen die met een bewegende instelling hun eigen lus krijgen in plaats van blockRun(). Alleen osc: via blockRun() liep elke sample door drie losse
// stukken code, en hing de snelheid af van hun plek in het geheugen (zie METINGEN.md)
template <class W> constexpr bool ownMove() { return false; }
template <> constexpr bool ownMove<WOsc>() { return true; }
template <class W, int NIN, int NOUT>
void blockT(void* p, const float* const* in, const uint32_t* step, float* out, float* ob, uint32_t n) {
  float x[NIN + 1];
  bool moving = false;
  for (int k = 0; k < NIN; k++) { x[k] = *in[k]; if (step[k] && (settings<W>(0) >> k & 1)) moving = true; }
  runT<W>(p, x, out);
  keep<NOUT>(out, ob, 0);
  if (moving && ownMove<W>()) {
    const float* q[NIN + 1];
    for (int k = 0; k < NIN; k++) q[k] = in[k];
    for (uint32_t s = 1; s < n; s++) {
      for (int k = 0; k < NIN; k++) { q[k] += step[k]; x[k] = *q[k]; }
      runW(*static_cast<W*>(p), x, out, 0);
      keep<NOUT>(out, ob, s);
    }
    return;
  }
  if (moving) return blockRun(&runT<W>, p, NIN, NOUT, in, step, out, ob, n);
  for (uint32_t s = 1; s < n; s++) {
    for (int k = 0; k < NIN; k++) if (!(settings<W>(0) >> k & 1)) x[k] = in[k][s * step[k]];
    tickW(*static_cast<W*>(p), x, out, 0);
    keep<NOUT>(out, ob, s);
  }
}
template <> void blockT<WDelay, DIREK_NIN[DIREK_DSP_DELAY], 1>(void* p, const float* const* in, const uint32_t* step, float* out, float* ob, uint32_t n) {
  static_cast<WDelay*>(p)->runBlock(in, step, out, ob, n);
}
template <> void blockT<WDelayRd, DIREK_NIN[DIREK_DSP_DELAY_RD], 1>(void* p, const float* const* in, const uint32_t*, float* out, float* ob, uint32_t n) {
  static_cast<WDelay*>(p)->readBlock(*in[0], out, ob, n);
}
struct Entry {
  uint8_t op;
  uint32_t size;                                     // bytes, een veelvoud van 8
  void (*init)(void*, float, Buf);
  void (*run)(void*, const float*, float*);
  void (*block)(void*, const float* const*, const uint32_t*, float*, float*, uint32_t);
  uint32_t rate;                                     // zie rateMask
};

#define DIREK_ENTRY(C, W) {DIREK_##C, (uint32_t)((sizeof(W) + 7) & ~(size_t)7), &initT<W>, &runT<W>, &blockT<W, DIREK_NIN[DIREK_##C], DIREK_NOUT[DIREK_##C]>, rateMask<W>(0)},
const Entry kTable[] = {DIREK_DSP_LIST(DIREK_ENTRY)};
#undef DIREK_ENTRY

#define DIREK_OPS(C, W) DIREK_##C,
constexpr uint8_t kOps[] = {DIREK_DSP_LIST(DIREK_OPS)};
#undef DIREK_OPS
constexpr bool inOrder(int i) { return i >= (int)sizeof kOps || (kOps[i] == DIREK_DSP_FIRST + i && inOrder(i + 1)); }
static_assert(inOrder(0) && sizeof kOps == DIREK_NTYPES - DIREK_DSP_FIRST, "DIREK_DSP_LIST moet alle DaisySP-nodes uit nodes.json bevatten, in dezelfde volgorde");

// Een object dat nog op een andere samplerate staat: zijn afhankelijke setters doen het bij deze aanroep opnieuw.
inline void tune(uint8_t op, void* obj) {
  const uint32_t mask = kTable[op - DIREK_DSP_FIRST].rate;
  const bool line = op == DIREK_DSP_DELAY || op == DIREK_DSP_DELAY_RD;
  if (!mask && !line) return;
  uint32_t& f = static_cast<Fresh*>(obj)->fresh;     // elke wrapper met Cache begint met Fresh
  if ((f >> 16) == gId) return;
  f = (f & 0xFFFFu) | (gId << 16) | mask;
  if (line) static_cast<WDelay*>(obj)->tune();
}

}  // namespace

void setRate(float rate, float up) {
  if (rate == gRate) return;
  gRate = rate; gUp = up; gLog = log2f(up); gId = (uint32_t)(rate * 32768.0f);
}

uint32_t size(uint8_t op) { return kTable[op - DIREK_DSP_FIRST].size; }

void delayWrite(void* obj, float in, float fb, float y) { static_cast<WDelay*>(obj)->write(in + fb * y); }

void delayWriteBlock(void* obj, const float* in, uint32_t si, const float* fb, uint32_t sf, const float* y, uint32_t sy, uint32_t n) {
  WDelay* const d = static_cast<WDelay*>(obj);
  float buf[DIREK_BLOCK_MAX];
  for (uint32_t s = 0; s < n; s++) { buf[s] = *in + *fb * *y; in += si; fb += sf; y += sy; }
  d->writeBlock(buf, n);
}

uint32_t delaySamples(float time) { return (uint32_t)(int32_t)delayClamp(time * gRate); }

void init(uint8_t op, void* obj, float sampleRate, Buf buf) { kTable[op - DIREK_DSP_FIRST].init(obj, sampleRate, buf); }

// NaN en oneindig komen een DaisySP-object niet in: zo'n sample telt als 0. Een filter of fase zou ze anders voor altijd onthouden.
// delay en delay.rd niet: die kijken na wat ze in de lijn schrijven (zie WDelay), en grenzen hun tijd zelf af.
static bool guarded(uint8_t op) { return DIREK_GUARD && op != DIREK_DSP_DELAY && op != DIREK_DSP_DELAY_RD; }

void process(uint8_t op, void* obj, const float* in, float* out) {
  tune(op, obj);
  float x[DIREK_DSP_MAXIN];
  if (guarded(op)) {
    for (int k = 0; k < DIREK_NIN[op]; k++) x[k] = isUsable(in[k]) ? in[k] : 0.0f;
    in = x;
  }
  kTable[op - DIREK_DSP_FIRST].run(obj, in, out);
}

// Het blok met de foute samples op 0. Apart, want de kopie hoeft alleen op de stack als er iets mis is.
static __attribute__((noinline)) void blockBad(uint8_t op, void* obj, const float* const* in, const uint32_t* step, float* out, float* ob, uint32_t n) {
  float tmp[DIREK_DSP_MAXIN][DIREK_BLOCK_MAX];
  const float* q[DIREK_DSP_MAXIN];
  for (int k = 0; k < DIREK_NIN[op]; k++) {
    for (uint32_t s = 0; s < (step[k] ? n : 1); s++) tmp[k][s] = isUsable(in[k][s]) ? in[k][s] : 0.0f;
    q[k] = tmp[k];
  }
  kTable[op - DIREK_DSP_FIRST].block(obj, q, step, out, ob, n);
}

// een blok: de ingangen als pointer + stap. Elk type heeft zijn eigen lus (blockT), zonder sprong via de tabel per sample.
void processBlock(uint8_t op, void* obj, const float* const* in, const uint32_t* step, float* out, float* ob, uint32_t n) {
  tune(op, obj);
  if (guarded(op)) {
    bool good = true;
    for (int k = 0; k < DIREK_NIN[op]; k++) good &= step[k] ? finiteAll(in[k], n, kUsable) : isUsable(*in[k]);
    if (!good) return blockBad(op, obj, in, step, out, ob, n);
  }
  kTable[op - DIREK_DSP_FIRST].block(obj, in, step, out, ob, n);
}

}  // namespace dsp
}  // namespace direk

#endif  // DIREK_DAISYSP
