# Audio Events and Species Engine (`audio_events`)

Spec: `docs/ENGINES.md` section 7.

## Design and Invariants

- Wraps PANNs (sound event detection) and BirdNET-Analyzer (avian species) behind `PannsWrapper` and `BirdNetWrapper` (`src/signaltrace/engines/audio/backends.py`).
- **Location filter disabled:** `BirdNetWrapper.detect()` enforces `use_location_filter=False` so claimed location is never passed to the detector.
- **Uncalibrated confidences:** All raw event and species confidences carry `calibrated: false`.
- **Species hints only:** Until a species range dataset and its licence are approved, `AudioEventsEngine` returns `likelihood = None` and reports species detections as hints.

## Perturbation Robustness Suite

`src/signaltrace/engines/audio/perturbation.py` evaluates detector degradation under:
- Additive Gaussian noise across SNR levels (`30 dB`, `10 dB`, `0 dB`, `-10 dB`)
- Simulated lossy re-encoding (`3400 Hz` 4th-order Butterworth low-pass + 8-bit uniform quantization)

### Baseline Offline Fixture Curve (`test_perturbation_suite_produces_degradation_curve`)

On the deterministic 880 Hz synthetic tone fixture (`seed=0`, proxy spectral-ratio detector):
- `snr_30db` and `snr_10db` retain peak detection;
- `snr_-10db` degrades mean confidence and/or drops detections below threshold;
- `lossy_reencode_3400hz_8bit` preserves in-band (< 3.4 kHz) energy while attenuating high-frequency harmonics.

*(Replace/extend this table with real PANNs CNN14 and BirdNET-Analyzer measurements once model weights and licences are approved.)*

## Known Limits

- Event and species confidences are uncalibrated until fitted on validation data.
- Short clips (`< min_duration_s`) or clipped audio (`clipping_fraction > max_clipping_fraction`) are marked `degraded`.
- Heavy lossy audio compression or noise suppression can mask bird calls and environmental cues.
