# Biometric Voice Recognition System — Fundamental Architecture

*As of 2026-12-21 · Freebuff*

**Status:** Architecture baseline for review. This document contains no implementation code.

> [!IMPORTANT]
> Voice is not a fixed password. Natural speech changes with the phrase, health, mood, age, and microphone. This design compares a mathematical voice model, checks liveness, and applies a policy before any action. It does not match one exact waveform or one exact frequency.

## 1. Purpose and scope

This document defines a modular, vendor-neutral architecture for a voice biometric system. A person enrolls by speaking a few phrases. Later, the system compares a fresh voice sample with the stored voice model (a **voice template**). If identity, liveness, and policy checks pass, a **responder** acts. Examples of actions are: speak a personal greeting, sign the person into an app, or send an unlock command to a door controller.

The first release should use **verification (1:1)**: the user claims an account, and the system checks that voice against that account. **Identification (1:N)** is optional. It searches all enrolled users without a claimed account. It has a higher risk of a false match, so it should start with low-risk actions only.

### 1.1 Goals

- Enroll a person with clear consent and a trusted identity check.
- Verify a claimed person from a fresh voice sample.
- Optionally identify an enrolled person without a claimed account.
- Reject poor audio, replayed audio, and suspected synthetic or converted speech.
- Return a clear result: match, no match, retry, step up, or fail.
- Run an allowed action only after a match. Never run an action from the client.
- Let a user revoke the voice template and delete biometric data.
- Audit decisions and model versions without storing raw audio.
- Change models and thresholds safely, with a rollback path.

### 1.2 Out of scope

- Speech-to-text dictation or meeting transcription.
- Voice commands as a security boundary. Spoken words can request an action, but they never approve it.
- Exact waveform matching, single-frequency matching, or medical diagnosis.
- Client user-interface code, deployment scripts, or a trained model. This is the architecture that those items must follow.
- A promise that any voice check is fully spoof-proof. No such promise is realistic.

### 1.3 Planning assumptions

These are starting assumptions, not confirmed business requirements.

- About 10,000 to 100,000 enrolled people and up to 10 checks per second at peak.
- One or more languages and locales. The challenge vocabulary and speech recognition must support each locale.
- Verification (1:1) is the main mode. Identification (1:N) is optional.
- Action targets (app, kiosk, door controller) have an API or a message interface.
- The system may be self-hosted, bought as a service, or a mix. Component interfaces stay the same.

### 1.4 Functional requirements

| ID | Requirement | Success condition |
|---|---|---|
| FR-01 | Capture and check audio quality | Poor or empty samples are rejected before matching. |
| FR-02 | Enroll a user | An active template exists only after consent, identity proofing, accepted samples, and an activation test. |
| FR-03 | Verify 1:1 | The claimed user is matched or rejected within the session time limit. |
| FR-04 | Identify 1:N (optional) | A user is returned only when the top score passes the stricter 1:N threshold and the margin rule. |
| FR-05 | Check liveness and challenge | Replays, stale sessions, reused challenges, and flagged synthetic audio do not produce a match. |
| FR-06 | Trigger a response | Only the responder acts, and only with a valid single-use grant for an allowlisted action. |
| FR-07 | Manage the template lifecycle | Users and authorized staff can suspend, revoke, and delete a template. |
| FR-08 | Audit and explain internally | Every decision has a reason code, score, policy version, and model version in the audit log. |
| FR-09 | Version policy and models | Thresholds, models, and prompts are versioned. A change can be evaluated, rolled back, and traced. |

### 1.5 Non-functional requirements

| ID | Requirement | Target |
|---|---|---|
| NFR-01 | Fail closed | If a required check, key, template, or audit write fails, the system does not approve the action. |
| NFR-02 | Latency | Target p95 of 2 seconds or less from end of speech to response. Measure each stage. |
| NFR-03 | Availability | 99.9% monthly for verification in production, with a documented degraded mode and fallback sign-in. |
| NFR-04 | Privacy | Raw audio is ephemeral by default. Templates are encrypted and treated as biometric data. |
| NFR-05 | Security | Server-side decisions, least privilege, strong internal identity, and tamper-evident audit. |
| NFR-06 | Scale | Stateless request handling, separately scalable inference workers, and bounded audio size. |
| NFR-07 | Fairness and access | Fallback access exists. Accuracy is reported for relevant user groups and devices. |
| NFR-08 | Upgradability | Templates record their model version. A model change never mixes incompatible embeddings. |

## 2. Key design decisions

| ID | Decision | Reason |
|---|---|---|
| D1 | Compare speaker embeddings, not exact waveform or frequency. | Natural speech never repeats the same waveform or pitch. Embeddings capture voice character across phrases. |
| D2 | Make 1:1 verification the primary mode. | One comparison has less false-match risk than a search across many users. |
| D3 | Decide on the server, never on the client. | A modified app or browser can fake any local result. |
| D4 | Keep quality, liveness, challenge, identity, policy, and action separate. | Each has one job. A high voice score must not hide a failed liveness check. |
| D5 | Do not store raw audio by default. | This reduces privacy risk. Store only what the checks need and what the user agreed to. |
| D6 | Use one-time challenges and single-use action grants. | This limits replay and limits the damage of a leaked approval. |
| D7 | Bind each template to an embedding model version. | Embeddings from different models cannot be compared. |
| D8 | Start with a modular core, not many microservices. | Split inference workers first. Split other parts only when a measured need appears. |
| D9 | Treat voice as one factor. | High-value actions need a second factor, such as a badge, PIN, hardware key, or human approval. |

## 3. What "voice match" means

### 3.1 Waveform and frequency are not identity keys

A microphone turns air pressure into a waveform. A spectrum shows how much energy is at each frequency. Frequency and wavelength are linked by `frequency = speed of sound / wavelength`. In air, a 100 Hz tone has a wavelength of about 3.4 m. A 1 kHz tone has a wavelength of about 34 cm. These numbers describe the sound, not the person.

A person does not make one stable frequency. Pitch changes with the phrase, mood, health, and age. Many people share the same pitch range. Room noise and the microphone change the spectrum. The identity signal is in the combination of many features across several frames: voice quality (timbre), resonance (formants), pitch movement, timing, and speaking style.

Useful speech energy is mostly below 8 kHz. This design captures **16 kHz mono** audio. A phone channel may pass only about 300 to 3400 Hz. That narrow band removes high-frequency detail. Test a narrowband channel separately. Do not reuse wideband thresholds for it.

| Signal property | Can it identify a person alone? | Why |
|---|---|---|
| Exact waveform | No | Every utterance has a different waveform, even from the same person. |
| Pitch (fundamental frequency, F0) | No | It changes with the phrase, emotion, illness, and age. Many people share similar ranges. |
| Spectrum and formants | Partly | They carry useful voice character, but the microphone and room change them. |
| Speaking style and rhythm | Partly | Useful, but it changes with context and language. |
| Combination over several phrases | Yes, with a calibrated score | A learned speaker model can combine these cues and measure similarity. |

### 3.2 From audio to a voice template

1. Split the audio into short frames. Remove silence with voice activity detection.
2. Turn each frame into spectral features. A common front end uses filter-bank or MFCC features. MFCC means mel-frequency cepstral coefficients, a compact description of the short-term spectrum.
3. A **speaker embedding model** reads the feature sequence and returns one fixed-length vector, such as 192 numbers. It learns voice character rather than the words.
4. Enrollment stores one or more embeddings as an encrypted **voice template**. Verification creates a new embedding and compares it with the template.

| Weak approach | Why it fails | This design instead uses |
|---|---|---|
| Compare two waveforms sample by sample | The room, microphone, health, and timing change the waveform every time. | A speaker embedding plus a calibrated similarity score. |
| Match one frequency or pitch | Pitch changes constantly and is not unique. | Many spectral and time features in one embedding. |
| Use one shared secret phrase | Anyone can repeat it. Anyone can record the enrolled user saying it. | A fresh one-time challenge plus liveness detection. |
| Let the client say "match" | A modified client can fake the result. | A server-side decision and a single-use action grant. |
| Accept when the top score is high | A replay, synthetic voice, or poor audio can score high. | Every gate must pass, and policy decides. |

### 3.3 Two matching modes

| Aspect | Verification (1:1) | Identification (1:N), optional |
|---|---|---|
| Input | A claimed account and a fresh sample | A fresh sample only |
| Compare against | That account's active template | All active templates with the same model version |
| Accept rule | Score at or above the 1:1 threshold | Top score above the 1:N threshold **and** a clear gap to the second score |
| Main risk | Another person or a replay matches the claim | A false match grows with the number of templates searched |
| First use | Greeting, sign-in assistance, access with another factor | Low-risk personalization, such as a kiosk greeting without a claimed profile |

Voice is not guaranteed to be unique. Twins, close relatives, and good impersonators can be hard to separate. Use a second factor where the action has real value.

## 4. System architecture

### 4.1 Component view

```text
                     +--------------------------+
  User + microphone  | Capture client           |<-- challenge code, result
  browser, mobile,   | kiosk, phone, or app     |
  or kiosk           +------------+-------------+
                                  | TLS / WebRTC
                                  v
                     +--------------------------+
                     | API gateway              |
                     | auth, limits, size caps  |
                     +------------+-------------+
                                  |
                                  v
  +------------------ Voice Session Orchestrator -------------------+
  | session state | one-time challenge | attempt limits | decisions  |
  +----+------------------+------------------+------------------+------+
       |                  |                  |                  |
       v                  v                  v                  v
  +----------+    +-------------+    +-------------+    +------------------+
  | Quality  |    | Liveness /  |    | Challenge   |    | Speaker          |
  | gate     |    | PAD         |    | ASR         |    | embedding service|
  +----+-----+    +------+------+    +------+------+    +--------+---------+
       |                 |                  |                    |
       +-----------------+--------+---------+--------------------+
                                 |
                                 v
                       +-------------------+
                       | Matcher / scorer  |<====> Encrypted template store
                       | cosine + calibr.  |       (keys in KMS/HSM)
                       +---------+---------+
                                 |
                                 v
                       +-------------------+      +----------------------+
                       | Policy / decision |----->| Audit + metrics      |
                       +---------+---------+      | append-only, redacted|
                                 |                +----------------------+
                                 v
                       +-------------------+
                       | Action responder  |-----> Allowlisted target:
                       | single-use grant  |       voice reply, app, door
                       +-------------------+

  Enrollment/admin console ---> Enrollment service ---> orchestrator + template store
  Model registry --------------signed models/config----> inference + policy
```

*Figure 1. Logical components. Audit receives events from the main components. The model registry is not on the request path.*

### 4.2 Component responsibilities

| Component | Responsibility | Key rule |
|---|---|---|
| Capture client | Show the challenge, capture audio, stream it, show the result. | Untrusted. It gets no template, threshold, score, or action grant. |
| API gateway | Terminate TLS, authenticate callers, apply rate limits, size caps, and routing. | Reject traffic over limits before it reaches a worker. |
| Voice Session Orchestrator | Run one session state machine: challenge, time limit, attempt count, calls to checks, final request to policy. | No check is skipped. A timeout ends the session. |
| Quality gate | Resample, find speech, and measure signal quality. | Bad audio returns RETRY, not NO_MATCH. |
| Liveness / PAD | Run passive presentation attack detection and check session freshness. PAD means presentation attack detection. | Its result is separate. A high voice score cannot override a fail. |
| Challenge ASR | Check that the spoken response matches the one-time prompt. ASR means automatic speech recognition. | The prompt must be unused, unexpired, and matched. |
| Speaker embedding service | Run the pinned speaker model and return a normalized embedding plus its model version. | No internet egress. Model files are signed and pinned. |
| Matcher / scorer | Compare the new embedding with active templates. Use cosine similarity and a calibrated score. | Compare only templates with the same model version. |
| Policy engine | Combine all check results with the action risk tier and account state. Return a decision. | All required gates must pass. Default is deny. |
| Action responder | Execute one allowlisted action with a single-use grant. | Verify signature, time limit, target, and prior use. Be idempotent. |
| Encrypted template store + KMS/HSM | Hold encrypted embeddings and metadata. Manage per-user keys through a key service. | No raw audio. No template export. All access is audited. |
| Enrollment / admin service | Record consent and identity proofing, collect samples, activate, suspend, revoke, and delete templates. | Separate privileged access. A user cannot self-activate a template without proofing. |
| Audit + monitoring | Store decision events and redacted metrics. | Append-only. No raw audio, embeddings, full challenge, or tokens. |
| Model and policy registry | Distribute signed model files and versioned thresholds. | A change needs evaluation, approval, and a rollback path. |

If the product needs spoken commands, add a separate intent recognizer. It maps recognized text to a short list of intents for that verified user. The policy engine, not the recognized text, chooses and approves the action.

### 4.3 Trust boundaries and deployment units

- **Device edge (untrusted).** The microphone, browser, app, and network can be modified. Treat every client message as input, not as proof. Audio can also be injected below the app layer. Some high-risk cases need a trusted capture device or hardware attestation.
- **Service zone (private).** Only the API gateway is reachable from outside. Services use mutual TLS or workload identity. Each service can call only the services it needs. Inference workers have no outbound internet access.
- **Data and key zone (restricted).** The template store, database, audit store, and KMS/HSM live here. Application operators cannot list or export templates. Break-glass access needs approval and is audited.
- **Admin plane (separate).** Enrollment and policy changes use strong staff authentication, role-based access, and two-person approval for threshold changes.
- **Action network.** The responder can reach only allowlisted targets. The target checks the signed grant before it acts.

For the first release, use three deployable units: (1) a core app with gateway, orchestrator, policy, enrollment, and audit outbox; (2) stateless inference workers for quality, liveness, speech recognition, and embeddings; and (3) responder adapters for each target type. Use managed databases and a managed key service. Split the matcher from the core only when 1:N search or load needs it.

## 5. Data model and template lifecycle

### 5.1 Main entities

| Entity | Important fields | Notes |
|---|---|---|
| User | Internal user ID, status, locale, policy group | Link to the existing account system. Do not use voice data as the account key. |
| ConsentRecord | User ID, notice version, scope, timestamp, withdrawal time | Immutable. A new consent version creates a new record. |
| Enrollment | Enrollment ID, user ID, proofing reference, status, sample IDs, operator ID | Shows that identity proofing happened before voice collection. |
| VoiceTemplate | Template ID, user ID, encrypted embeddings, embedding model version, pipeline version, key reference, state, timestamps | Biometric data. Never store in logs or analytics. |
| VerificationSession | Session ID, mode, claimed user ID (optional), action, challenge hash, time limit, attempt count, state | Short-lived. The challenge value is shown once and stored as a hash. |
| MatchResult | Session ID, candidate IDs, similarity score, calibrated score, threshold version, liveness result, ASR result, decision, reason code | Internal only. Clients do not receive raw scores. |
| ActionGrant | Grant ID, user ID, session ID, action, target, issue time, expiry, policy version, signature | Single use. Sent only from the responder to the target. |
| Policy | Policy ID, version, action, risk tier, thresholds, retry and step-up rules, approval record | Versioned and signed. Changes are controlled. |
| AuditEvent | Event ID, time, actor, event type, session ID, decision, reason code, model and policy versions, target result | Append-only. Redacted. No raw audio or templates. |

### 5.2 Template lifecycle

```text
PENDING ---> ACTIVE ---> SUSPENDED
               |             |
               |             +--- review passes ---> ACTIVE
               |             +--- risk or request --+
               +--- withdrawal or compromise --------+---> REVOKED ---> DELETED
```

- **PENDING:** The enrollment is collecting samples. It cannot be used for any check.
- **ACTIVE:** The template passed the activation test and can be used.
- **SUSPENDED:** The template is blocked during a review. It cannot match. It returns to ACTIVE only after review and a new test.
- **REVOKED:** The template is permanently off after withdrawal, a security event, or a staff action. No new check can use it.
- **DELETED:** The wrapped data key is destroyed. This makes the encrypted embeddings unreadable. Keep only the minimal record required by law or audit.

A new enrollment never overwrites an active template. Write a new template version and switch to it only after activation. Then revoke the old version. A model change also creates a new template version, because embeddings from different models are not compatible.

### 5.3 Data retention

| Data | Default handling | Notes |
|---|---|---|
| Raw audio | Process in memory and discard after feature extraction. | Any retention for debugging, training, or quality review needs separate consent, encryption, limited access, and a short set period. |
| Embeddings and templates | Encrypted for the life of the enrollment. | Delete with the template. Destroy the wrapped key to make backups unreadable as they expire. |
| Enrollment and consent records | Keep while the enrollment is active and for the required legal period after withdrawal. | Access on a need-to-know basis. |
| Session state | Keep only for the session time limit and a short result window. | Store in a cache with expiry. Do not use it as the audit log. |
| Audit events | Keep for the compliance schedule, such as one year. | No raw audio, embeddings, full challenge, or tokens. |
| Logs, traces, and metrics | Short retention with redaction at the source. | No voice data, user secrets, or template metadata in shared telemetry. |

Set exact periods with legal review and the product owner. If a user withdraws consent, revoke the template at once and delete it on the agreed schedule. Keep the small set of records that the law requires, with access limited.

## 6. Core flows

### 6.1 Enrollment

Enrollment creates the reference template. It is an identity process, not only a recording step.

1. **Start.** An operator or an authenticated user starts an enrollment in the admin service. Record the proofing method, proofing reference, consent version, scope, and locale. Stop if consent or proofing is missing.
2. **Prove identity.** Use an existing trusted method, such as an in-person ID check, an existing multi-factor sign-in, or a verified employee onboarding record. A voice check cannot prove who someone is at first contact.
3. **Collect samples.** The orchestrator opens 3 to 5 accepted samples across at least two sessions. Each session uses a fresh one-time prompt. Collect normal speech in the conditions expected at use, such as a quiet room and one or two common devices.
4. **Check each sample.** Run the quality gate, liveness check, and challenge check. If a sample fails, discard it and ask for another within the sample limit. Never add a failed sample to the template.
5. **Store the template.** The embedding service returns one embedding and its version for each accepted sample. Encrypt the embeddings and save them with state `PENDING`. Discard the raw audio.
6. **Activate.** After enough samples pass, run an activation test with a fresh sample. It must pass every gate and match the provisional template. Set the state to `ACTIVE` in one transaction and tell the user. If it fails, collect more samples or stop.
7. **Give the user control.** The user can see that voice sign-in is active, test it, re-enroll, or revoke it. Audit every staff action.

| Prompt style | How it works | Good for | Trade-off |
|---|---|---|---|
| Text-dependent | The user speaks fresh random digits or words. Speech recognition checks the answer. | Standard access and greetings | Speech recognition errors cause retries. Each locale needs a tested digit or word set. |
| Text-independent | The user says any sentence on a given topic. Only voice character is scored. | Low-risk personalization and extra enrollment variety | It is easier to replay. It relies more on liveness detection. |

### 6.2 Verification (1:1) with response

1. **Request.** The user selects an account and an action in the app, browser, or kiosk. The API gateway authenticates the request and creates no trust in client-side claims. The orchestrator creates a session with a time limit (60 seconds in this example), an attempt count, a policy version, and a challenge. It stores only the challenge hash.
2. **Challenge.** The orchestrator creates a random one-time prompt from a secure random source. For example, six digits that expire in 30 seconds. The client shows the prompt to the user. The prompt is not a secret from the user.
3. **Stream.** The client shows the prompt and streams the spoken answer over WebRTC or a WebSocket. The server enforces duration and byte caps, accepts one audio stream per session, and ends the session at its time limit.
4. **Quality.** The quality gate checks that speech is present, long enough, and clear. If the audio is poor and attempts remain, return `RETRY`. If attempts are exhausted, deny. Do not run identity matching on unusable audio.
5. **Liveness and challenge.** Run liveness detection and speech recognition. Check that the prompt is unused, unexpired, and spoken correctly. A failed liveness check or reused prompt gives `REJECT`. A prompt that is not recognized uses one attempt and returns `RETRY` while attempts remain.
6. **Embedding and score.** The embedding service creates an embedding with the pinned model. The matcher loads only the claimed user's `ACTIVE` template. The model version must match. The matcher computes cosine similarity and a calibrated score. If there is no active template or the version does not match, do not compare across versions. Offer another sign-in method.
7. **Policy.** The policy engine checks every required gate: usable quality, liveness pass, fresh and correct challenge, score at or above the threshold, active account, active template, no lockout, and an action allowed for that risk tier. Missing or failed data means deny.
8. **Respond.** On a pass, policy returns `MATCH`. The responder requests a single-use grant, bound to the user, session, action, target, and policy version. It runs the allowlisted action and gets the result. For a door, the door controller checks the signed grant before it unlocks. If the responder times out, mark the result as unknown and query the target. Do not send the command twice.
9. **Reply.** For a low-risk action, the app or kiosk can show or speak a personal reply after the action succeeds. On a failure, use a short, neutral message and offer another method. Never send scores, thresholds, or gate names to the client.
10. **Audit.** Append one event with the result, reason code, policy and model versions, timings, and action status. Do not include raw audio, embeddings, the full challenge, or tokens.

### 6.3 Identification (1:N), optional

1. The user starts an identification session for a low-risk action, for example a visitor greeting at a kiosk with no selected profile. No account is claimed.
2. The session uses the same prompt, streaming, quality, liveness, speech recognition, and embedding steps as verification.
3. The matcher searches only `ACTIVE` templates with the same model version, tenant, and policy group. It returns the top candidates and their normalized scores.
4. The policy engine accepts only when the top score is at or above the 1:N threshold, the gap to the second score is at or above the margin, and all other gates pass. If the result is close, return `STEP_UP` or `NO_MATCH`.
5. The responder may run only a low-risk action. It must not reveal account details, secrets, or private preferences. For access, ask the user to claim an account and use 1:1 verification plus another factor.

The 1:N threshold and margin depend on the number of templates and the model. Set them by direct evaluation; do not copy the 1:1 threshold. Section 7.2 explains why.

### 6.4 Decision and response matrix

| Result | When it applies | System behavior | Message to client |
|---|---|---|---|
| `MATCH` | Every required gate passes and policy allows the action. | Issue a single-use grant. Run the allowlisted action. | `verified`, plus a safe reply after the action succeeds. |
| `RETRY` | Audio quality is poor or the prompt was not recognized, and attempts remain. | Keep the same action request. Issue a new challenge or allow a new recording within the limit. | `retry`, with a simple tip such as "Try again in a quieter place." |
| `STEP_UP` | 1:N match is too close to the next candidate, or policy requires a second factor. | Do not act yet. Require the configured second factor or claimed-account flow. | `step_up`, with the available fallback method. |
| `NO_MATCH` | The score is below the threshold. | Deny. Count the attempt. Apply backoff or lockout rules. | `not_verified`, with a generic message and another method. |
| `REJECT` | Liveness fails, the prompt is expired or reused, or a replay is suspected. | Deny at once. Write a security event. | Same generic message as `NO_MATCH`. |
| `LOCKED` | The attempt limit is reached. | Deny until the cool-down ends or a second factor clears the session. | `locked`, with a time or fallback guidance. |
| `NO_TEMPLATE` | The user has no active template, the consent is withdrawn, or the template is suspended. | Do not match. Offer enrollment or another method. | `not_enrolled`, with sign-in help. |
| `UNAVAILABLE` | A required check, key, template, or durable audit write is not available. | Fail closed. Do not approve. | `unavailable`, with another sign-in method. |

A temporary technical failure must never become a match. It also must not lock a real user out for long. Show the fallback method first and keep the message free of internal detail.

### 6.5 User-visible wording

Use short, neutral messages. Do not reveal a score, a threshold, or which gate failed. Use the same message for a failed match and a suspected spoof. Tell the user what to do next: try again, use a PIN, use a badge, or contact support. Speak a personal greeting only after a verified match.

## 7. Matching and decision policy

### 7.1 Processing and quality gates

| Stage | What happens | Starting requirement |
|---|---|---|
| Capture | The client records one channel at 16 kHz and sends it in a bounded stream. | Prefer unprocessed audio. Turn off echo cancellation, noise suppression, and automatic gain control where the device allows it. Test any channel that cannot turn them off. The client does not change the audio after capture. |
| Preprocess and find speech | Resample to the model rate, remove DC offset, limit the band, and find speech frames with voice activity detection. | Keep one pipeline for enrollment and verification. Do not use heavy noise reduction before liveness detection; it can remove spoof clues. |
| Quality gate | Measure speech duration, signal-to-noise ratio, clipping, and the number of speakers. | Starting gates for the pilot: at least 2.0 seconds of speech, signal-to-noise ratio at or above 15 dB, clipping in less than 1% of samples, and one main speaker. Tune these with device data. Never lower a gate just to pass bad audio. |
| Liveness and challenge | Run passive presentation attack detection and check the spoken one-time prompt. Check that the prompt is fresh and unused. | PAD and prompt results are separate gates. Set the PAD threshold from attack tests. Record the PAD model version. |
| Embedding | Run the pinned speaker model and front end. Return a normalized embedding and all version IDs. | Use the same front end and model for enrollment and verification. |
| Score | Compare the new embedding with the enrolled embeddings using cosine similarity. Aggregate the scores with the fixed template rule. Calibrate the result. | The aggregation rule is fixed with the model and tested. Compare only templates with the same model version and pipeline version. |
| Decision | Combine every gate with the risk tier, account state, and attempt rules. | Every required gate must pass. Default is deny. |

These numbers are starting points. Change them only with labeled evaluation data. For example, a very noisy but genuine caller may need a better microphone, not a lower quality threshold.

### 7.2 Scores, thresholds, and error rates

Cosine similarity is high when two embeddings point in a similar direction. A raw similarity is not a probability. Calibrate it on development data for the exact model, front end, channel, and prompt style. Then set a threshold for each action risk tier. Calibration methods include Platt scaling, isotonic regression, or cohort normalization. Store the calibration version with the threshold.

|  | Same person is speaking | A different person is speaking |
|---|---|---|
| System accepts | True accept | **False accept** |
| System rejects | **False reject** | True reject |

- **FAR (false accept rate):** false accepts divided by all attempts by different people.
- **FRR (false reject rate):** false rejects divided by all attempts by the real user.
- **EER (equal error rate):** the point where FAR and FRR are equal for one model and test set. It summarizes a model. It is not a good operating threshold by itself.
- A lower threshold accepts more real users and more impostors. A higher threshold does the opposite. Pick the point that matches the action risk, then check user friction and completion rate.
- For 1:N, also measure rank-1 accuracy, false positive identification rate (FPIR), and false negative identification rate (FNIR). Include unknown speakers who are not enrolled. An open-set system must reject them.
- Liveness has its own errors. APCER is the attack presentation classification error rate: attacks accepted as live. BPCER is the bona fide presentation classification error rate: real users rejected as attacks. Report both by attack type.

| Risk tier | Example action | Identity mode | Liveness and challenge | Extra controls | Illustrative false-accept target |
|---|---|---|---|---|---|
| 0 · Informational | Spoken greeting or non-sensitive preferences | 1:1 | PAD plus one-time digits | None | FAR at or below 1% in the pilot. No tested replay may pass. |
| 1 · Standard | App sign-in or kiosk profile | 1:1 | PAD plus one-time digits | Device-bound credential or PIN fallback. Step up after repeated failures. | FAR at or below 0.1% in the pilot. |
| 2 · High value | Door unlock, payment, or admin change | 1:1 | PAD plus one-time digits | Mandatory second factor (badge, PIN, hardware key) or human approval. | Voice is an added check, never the only gate. |

> [!WARNING]
> The false-accept targets in this table are examples for planning. They are not measured results and do not cover spoof attacks. Choose real targets from the pilot data. A low FAR for different people says nothing about whether a recording or synthetic voice will pass.

**Why 1:N needs a stricter rule.** If each single comparison had a 0.1% false-match chance, a search of 1,000 templates would have about a 63% chance of at least one false match if the comparisons were independent: `1 - (1 - 0.001)^1000 ≈ 0.63`. Real scores are correlated, so calibrate directly for the gallery size. This is why 1:N uses a stricter threshold, a clear gap to the second-best candidate, and low-risk actions only. Retries and repeated checks also raise the chance of a false accept. Count them in the risk budget.

### 7.3 Template updates and model changes

- **No silent template updates.** A cold, age, or a new microphone can change a voice. Offer guided re-enrollment through a verified route, such as after a PIN or existing multi-factor sign-in. Do not update a template from a weak match. If adaptive updates are added later, they need liveness, a second factor, a version history, a limit on changes, and a rollback path. Leave them out of the first release.
- **A model change makes old embeddings incompatible.** Evaluate the candidate model offline. Because old embeddings cannot be compared with new ones, re-enroll a cohort on the new version. Keep the old model workers pinned for users who have not moved. Recalibrate thresholds before cutover. Retire the old version only when no active template needs it or the migration deadline passes.
- **Other changes can also move scores.** Treat a new front end, voice activity rule, prompt style, codec, or capture setting like a model change. Record the pipeline version in every template and decision.
- **Keep model versions in the audit record.** A decision must be explainable months later. Store the model, front end, calibration, policy, and prompt-style versions.

### 7.4 Usability and fairness

- Allow a small number of retries (for example, two or three total attempts) and give a simple tip when audio is poor. Do not blame the user or reveal a spoof suspicion.
- Always show the fallback method. Voice must not trap a person who has a sore throat, a noisy room, or a speech difference.
- Test across gender, age, accent, speech and hearing differences, microphone type, bandwidth, noise, and language. Report results for each group that has enough data.
- Where a group has higher error rates, improve capture, prompts, and models, or route to fallback sooner. Do not fix fairness by lowering a security threshold.
- Do not infer demographics to change thresholds in secret. Use declared language and accessibility settings only to choose prompts and help.

## 8. Interfaces and contracts

These are logical contracts, not a final API specification. Use versioned JSON, UTC timestamps, and random opaque IDs.

### 8.1 Client and admin API

| Method and path | Purpose | Notes |
|---|---|---|
| `POST /v1/enrollment-sessions` | Start an enrollment with consent and proofing references. | Admin or authenticated self-service with a strong existing factor. |
| `WS /v1/enrollment-sessions/{id}/audio` | Stream enrollment samples. | One sample per connection. The final accepted sample can serve as the activation test. |
| `POST /v1/enrollment-sessions/{id}/activate` | Finalize an enrollment. | Succeeds only when sample count, quality, liveness, and activation test pass. |
| `POST /v1/verification-sessions` | Start a 1:1 or 1:N session for one action. | Server chooses the challenge. Client cannot choose the model or threshold. |
| `WS /v1/verification-sessions/{id}/audio` | Stream the spoken answer. | Single-use stream token bound to the session. Size, time, and format caps apply. |
| `GET /v1/verification-sessions/{id}` | Read the final result. | No raw scores, thresholds, or gate details. |
| `DELETE /v1/users/{user_id}/voice-template` | Revoke and delete a template. | Self-service requires a strong sign-in. Staff use needs a reason and audit. |

A verification request contains the mode, optional claimed user ID, action, and locale. The response contains a session ID, a prompt to show, an expiry, and an audio endpoint. For example:

```json
{
  "mode": "verify",
  "claimed_user_id": "usr_123",
  "action": "app.sign_in",
  "locale": "en"
}
```

```json
{
  "session_id": "vs_01J...",
  "challenge": {"type": "digits", "show": "4 1 9 2 7 3"},
  "expires_at": "2026-12-21T10:00:30Z",
  "audio_endpoint": "/v1/verification-sessions/vs_01J.../audio"
}
```

The prompt is shown to the user and stored only as a hash. The server checks the spoken answer against the stored hash or a protected expected value. The final result has a small, fixed set of values:

```json
{
  "session_id": "vs_01J...",
  "result": "verified",
  "reply_text": "Welcome back, Amina.",
  "retry_allowed": false,
  "next_step": null
}
```

`result` is one of `verified`, `not_verified`, `retry`, `step_up`, `locked`, `not_enrolled`, or `unavailable`. Raw similarity, calibrated score, threshold, and liveness details stay inside the trusted system. Use standard errors for transport and auth problems: 400 invalid request, 401 or 403 auth failure, 409 prompt already used, 413 too large, 429 rate limited, and 503 dependency unavailable. A 503 must never produce a match.

### 8.2 Action grant

A grant is a signed, short-lived message from the responder to one action target. For example, a door controller. The client never sees it.

```json
{
  "grant_id": "ag_01J...",
  "user_id": "usr_123",
  "session_id": "vs_01J...",
  "action": "door.unlock",
  "target": "door-west-2",
  "not_before": "2026-12-21T10:00:09Z",
  "expires_at": "2026-12-21T10:00:39Z",
  "single_use": true,
  "policy_version": "policy_2026_12_a",
  "key_id": "responder_key_7"
}
```

- The responder signs the grant with a key held in a key service. The target verifies the signature against a pinned public key.
- The target rejects a grant that is expired, not yet valid, for another action or target, or already used. Keep a replay record at least until expiry plus clock skew.
- Keep the grant lifetime short, such as 30 seconds. Sync clocks and allow a small skew.
- Use an idempotency key and a grant ID. If the responder times out, ask the target for status. Do not resend blindly.
- Only the orchestrator workload identity may call the responder. The responder can reach only allowlisted targets.

### 8.3 Internal events and service calls

- **Authentication.** Use mutual TLS or workload identity between services. Do not trust a user ID, score, or result header from the client.
- **Event.** `VerificationCompleted.v1` carries: event ID, time, session ID, actor, result, reason code, score bucket or score, threshold version, model and pipeline versions, PAD version, policy version, timings, grant ID, and target status. It carries no raw audio, embedding, full prompt, or token.
- **Durability.** Write the event through a transactional outbox. If the audit store cannot record a protected action, block that action.
- **Schema changes.** Version every message and contract. Reject unknown major versions.

## 9. Security and privacy

### 9.1 Threat model

| Threat | Example | Controls | Residual risk |
|---|---|---|---|
| Replay | An attacker plays a recording of the real user. | Fresh one-time prompt, short expiry, one stream per session, PAD, single-use grant, rate limits. | A real-time or device-level attack can still work. Use a second factor for value. |
| Synthetic or converted speech | Text-to-speech or voice conversion imitates the user. | Passive PAD, spoken challenge, attack testing with current and older generators, score and PAD monitoring. | No liveness model stops every attack. Re-test as tools improve. |
| Enrollment impersonation | Someone enrolls with their own voice for another person's account. | Strong identity proofing, operator or trusted channel, user notice, re-verification, revocation. | A weak proofing step defeats every later voice check. |
| Malicious client or injected audio | A rooted phone or modified browser sends audio from a file. | Server-side decision, short session, trusted capture or device attestation for high risk, second factor. | A fully compromised trusted device is hard to detect. |
| Stolen template store | An attacker copies the database or a backup. | Per-user encryption, keys in KMS/HSM, least privilege, access alerts, crypto-shredding, short backup life. | A privileged memory attacker can see decrypted embeddings during a check. Treat embeddings as biometric data. |
| API abuse or denial of service | Floods of sessions or huge audio files. | Auth, rate limits, quotas, byte and time caps, queue limits, parsing in an isolated service, WAF. | A large distributed flood can still cost money or delay users. |
| Spoken command injection | The voice says "unlock all doors" or an ASR error creates a command. | ASR text is untrusted. Map to a small intent list, check permission and risk tier, use a second factor for high risk. | A valid but misunderstood intent can still be wrong. Confirm high-impact actions. |
| Insider or configuration tampering | Staff lowers a threshold or exports templates. | Role-based access, two-person approval for thresholds, signed policy, append-only audit, alerts, no template export. | Collusion is possible. Separate duties and review access. |
| Model supply chain | A tampered model file or dependency adds a hidden path. | Signed and pinned models, hashes, code review, dependency scanning, SBOM, no internet egress on workers. | A trusted build system can still be compromised. Monitor and rebuild. |
| Look-alike voices | A twin or close relative sounds similar. | Calibrated thresholds, liveness, limit retries, second factor for value. | Voice alone cannot separate every pair. Keep voice as one factor. |

### 9.2 Privacy and legal duties

A voice template is biometric data even when it is only a list of numbers. In many places it is sensitive personal data. Examples include the GDPR, which treats biometric data used for unique identification as a special category under Article 9, and the Illinois Biometric Information Privacy Act in the United States. Other countries and states have their own rules. Get qualified privacy counsel before collection. This section is not legal advice.

- **Give clear notice.** Explain the purpose, what is stored, how long it is kept, who can access it, and how to withdraw. Show the notice before the first recording.
- **Have a lawful basis.** Explicit consent may not fit every case. For employees, consent may not be freely given. Use the basis that counsel confirms.
- **Make voice optional.** Offer another sign-in method. Do not make voice a condition of work or service unless the law allows it and the need is clear.
- **Separate other uses.** Keeping raw audio, training models, or using voice for a new purpose needs a separate agreement, scope, and retention limit. Do not sell voice data or use it for ads.
- **Minimize data.** Raw audio is ephemeral by default. Templates are encrypted. Never put audio, embeddings, or prompts in logs, traces, or product analytics.
- **Support rights.** Let users see their voice sign-in status, withdraw, and request deletion. Verify the requester first. Explain that correction means re-enrollment, not editing a vector.
- **Automate retention.** Run a scheduled deletion job. Record proof that revoked templates and expired data are gone. State how backups expire.
- **Protect minors.** Get guardian consent where required. Avoid enrolling minors unless there is a strong, lawful need and extra review.
- **Check vendors.** Use a data processing agreement, no-retention or no-training terms, approved locations, a subprocessor list, and deletion proof. Your duties do not transfer to the vendor.
- **Assess before launch.** Run a data protection impact assessment and a security review before any real user is enrolled.

### 9.3 Baseline security controls

- TLS 1.3 for external traffic. Mutual TLS or workload identity inside. Private subnets and a narrow egress allowlist.
- Envelope encryption for templates with per-user or per-tenant data keys. Keys stay in a KMS or HSM. Rotate keys and separate key duties from data access.
- No routine staff access to templates. Break-glass access needs a reason, approval, and review.
- Role-based access, phishing-resistant multi-factor sign-in for staff, and two-person approval for policy, threshold, and model changes.
- Append-only, time-synchronized audit. Alert on template access failures, sudden accept spikes, PAD changes, threshold changes, and audit gaps.
- Encrypted backups with tested restores. Deletion must reach backups by their expiry or through key destruction.
- Secure build: code review, dependency scanning, secret scanning, signed artifacts, an SBOM, and regular penetration tests. Red-team the liveness checks with new attack types.
- Strict input limits: audio duration, byte size, codec, channel count, connections per session, and processing time. Parse untrusted files in a sandbox.

## 10. Deployment, reliability, and performance

### 10.1 Reference deployment

- **Edge zone:** load balancer, API gateway, web application firewall, and a media gateway for WebRTC or WebSocket streams. Only this zone accepts public traffic.
- **Application zone:** core app (orchestrator, policy, enrollment, admin API, audit outbox) and responder adapters. Private subnets with workload identity.
- **Inference zone:** autoscaled workers for quality, liveness, speech recognition, and embeddings. No outbound internet. Models are pulled from the registry, checked by hash, and pinned. GPU nodes are optional.
- **Data zone:** PostgreSQL for durable records, Redis for short-lived session and rate-limit state, the encrypted template store, KMS/HSM, and the append-only audit store. Add object storage only for explicitly consented retained audio.
- **Operations zone:** model and policy registry, CI/CD with signing, metrics, logs, and traces. Telemetry is redacted before it leaves the service.

Start with the three deployables from Section 4.3. Keep inference in its own pool so CPU or GPU scaling does not affect the core API. The registry is never on the request path. In production, use private networking, infrastructure as code, and automated rollback for every deploy.

### 10.2 Failure behavior

| Failure | Required behavior |
|---|---|
| Quality, liveness, or challenge service fails or times out | Return `UNAVAILABLE`. Do not skip the gate. |
| Embedding model, matcher, template store, or key service fails | Return `UNAVAILABLE`. Do not use stale or plaintext fallback copies. |
| Session store or challenge nonce store fails | Cannot create or continue a session. Return `UNAVAILABLE`. |
| Policy or model config is missing, expired, or fails signature check | Refuse to process sessions that need it. Alert the operators. |
| Durable audit write fails | Block protected actions until the outbox or audit path recovers. Never drop the event. |
| Responder times out or loses the reply | Mark the action as unknown. Query the target by grant ID before any retry. Never resend blindly. |
| Client disconnects | End the session at its expiry. Do not act on partial audio. |
| Queue delay passes the session expiry | Drop the work and return `RETRY` or `UNAVAILABLE`. Do not process stale audio. |

### 10.3 Performance budget

| Stage (after end of speech) | Illustrative p95 budget |
|---|---|
| Stream close, decode, voice activity, quality gate | 100 ms |
| Liveness detection | 150 ms |
| Challenge speech recognition | 250 ms |
| Speaker embedding | 250 ms |
| Matching, calibration, policy | 75 ms |
| Responder and target | 125 ms |
| **Total server budget** | **950 ms** |

The product target is p95 of 2 seconds or less from end of speech to response. That includes network time and client playback. Run liveness detection and speech recognition in parallel when possible. Measure on production hardware with real devices. Time spent speaking before this budget is separate.

### 10.4 Capacity and scale

- **1:1 is a single lookup.** It decrypts one template and makes one comparison. Scale it by adding stateless core replicas and inference workers.
- **1:N is a search.** For scale planning: 100,000 embeddings with 192 dimensions at 4 bytes each is about 77 MB before overhead. An exact scan in protected matcher memory can be practical at that size. Benchmark it first. Add an approximate nearest-neighbor index only if needed, and test its recall and false accepts again.
- **Sessions live in a cache with expiry.** Keep them in Redis or a similar store so any core replica can serve the next request.
- **Inference autoscales on queue delay.** Use separate pools for enrollment and verification if enrollment bursts would delay logins. Apply per-tenant quotas and reject excess work early.
- **Retries add load.** Rate-limit attempts per account, device, and network address. Do not let a failed check start an unlimited retry loop.
- **Example recovery targets:** 99.9% monthly availability, a 1-hour recovery time objective, and no loss of consent or audit records. Templates can be rebuilt by re-enrollment, but do not rely on that as the only plan. Confirm these targets with the business.

## 11. Evaluation, operations, and rollout

### 11.1 Evaluation data and metrics

Use data that is separate from the data used to tune thresholds. Keep the final test set locked until a release decision.

- Include genuine attempts and attempts by different people. Include unknown speakers for open-set 1:N tests.
- Cover multiple sessions, common devices, rooms, noise levels, codecs, languages, accents, ages, genders, and speech differences. Include twins or close relatives where possible.
- Include presentation attacks: replays at different distances and quality, text-to-speech, voice conversion, and edited recordings. Test current and older attack tools. Keep a frozen attack set for release checks and a fresh set for research.
- Do not assume a pretrained model was trained on suitable data. Ask the vendor about training data and evaluation, and test on your own population.

| Area | Metrics |
|---|---|
| Verification 1:1 | FAR, FRR, and completion rate at the chosen threshold. ROC or DET curve and calibration error. EER only as a model summary. |
| Identification 1:N | Rank-1 accuracy, FPIR, FNIR, and margin between top scores. Rejection of unknown speakers. |
| Liveness | APCER and BPCER by attack type, following the test reporting approach in ISO/IEC 30107-3. |
| Product | Retry rate, step-up rate, fallback use, p50 and p95 latency, error rate, and completion rate. |
| Fairness | The same metrics for each group with enough samples, with confidence intervals. |

Example release gates, to be agreed with the product owner and security lead:

- The chosen thresholds meet the FAR target on the locked test set, with a stated confidence bound.
- Liveness meets the agreed APCER and BPCER limits for the defined attack list.
- No high-value action can pass with voice alone.
- Fail-closed, revocation, deletion, and grant-replay tests pass.
- No unexplained accuracy gap remains for any group with enough data. Record any accepted gap with a mitigation and fallback plan.

### 11.2 Monitoring and audit

- Track counts by result, score distribution by model and pipeline version, quality rejects, PAD rejects, retries, fallback use, latency, and queue delay. Do not include user IDs when they are not needed.
- Alert on a sudden accept-rate jump, a PAD reject spike, template unlock failures, model-version mismatch, missing audit events, or a threshold change. A change to a threshold is a production change.
- Estimate real-world false accepts with a small, lawful audit that checks a sample of accepted sessions with a second factor or a human reviewer. Unverified accepted logs are decisions, not ground truth.
- Watch for drift by device, operating system, browser, language, and model version. Use complaint rates and fallback rates as weak signals, not as proof of accuracy.
- Recalibrate only with versioned data and a release record. Keep old metrics long enough to compare before and after a change.

### 11.3 Model and policy changes

1. Evaluate the candidate model, front end, prompt style, or threshold on the locked test set. Include liveness and fairness results.
2. Get approval and sign the model or policy package. Record the owner, date, and reason.
3. For a new embedding model, re-enroll a pilot group. Keep the old model workers pinned for everyone else.
4. For a threshold or calibration change without a new model, use shadow scoring if possible. Compare decisions without changing actions.
5. Roll out in steps. Keep rollback ready with the old signed package. Re-enroll or move users before retiring the old model.

### 11.4 Rollout phases

| Phase | Scope | Exit criteria |
|---|---|---|
| 0 · Foundations | Privacy and legal review, proofing design, data plan, threat model, model or vendor choice, test set, API contracts. No real users yet. | Approved lawful basis and impact assessment. Test set and baseline metrics exist. Fail-closed design review passes. |
| 1 · Closed pilot | Opt-in spoken greeting only (tier 0). 1:1 checks with liveness and one-time digits. No sensitive action. Always offer fallback. | Latency, FAR, FRR, and completion targets are met. PAD results are reviewed. No critical security finding remains open. |
| 2 · Controlled access | App sign-in or kiosk profile (tier 1), paired with a device-bound credential or PIN. Lockout and step-up live. Independent red-team review. | Targets are met across tested groups. Incident playbook and deletion drill are complete. Security and privacy sign-off. |
| 3 · Expansion | Optional 1:N personalization at more sites. High-value actions only with a mandatory second factor. Capacity and model-upgrade rehearsals. | Production readiness review passes. Load, restore, and model rollback tests pass. On-call ownership is set. |

Pause the rollout for any critical authentication bypass, any fail-open behavior, or a false-accept or liveness result outside the agreed limit.

### 11.5 Decisions to confirm before implementation

- Which actions are in each risk tier, and who approves that list?
- Is 1:N needed in the first release, or only 1:1?
- Which devices and channels must work, and is trusted capture needed for any tier?
- Which languages, digit prompts, and accessibility needs must be supported?
- What is the lawful basis, retention period, and rule for keeping any raw audio?
- Will the system be self-hosted, bought, or mixed? What data-location rules apply?
- How is identity proofing done, and what is the always-available fallback sign-in?
- Which second factor or hardware is required for door, payment, and admin actions?

## 12. Technology baseline

No technology stack exists in this project yet. These choices are sensible defaults, not commitments. The interfaces matter more than brand names. Select each option with a scored proof of concept on data that looks like your real users and devices.

| Layer | Sensible default | Notes |
|---|---|---|
| Capture | WebRTC media capture for browser and mobile, or native audio APIs where more control is needed. | Request unprocessed audio. Some operating systems and browsers still apply processing. Test those channels. |
| Edge | Existing layer-7 gateway or load balancer with a web application firewall. Add a media gateway and TURN server if direct browser media needs them. | TLS 1.3, rate limits, size caps, and short-lived stream tokens. |
| Core app | The team's existing backend stack. If greenfield, Python with FastAPI for easy model integration, or TypeScript with NestJS. | Use an explicit state machine and a transactional outbox. Do not hold session state only in process memory. |
| Durable and short-lived data | PostgreSQL for durable records; Redis for session state, used prompts, and rate limits. | Cache expiry and database retention are separate controls. |
| Template storage | Application-layer envelope encryption through a small template vault service and a KMS or HSM. | 1:1 decrypts one template into matcher memory. For 1:N, the matcher decrypts and searches only inside its protected service boundary. Do not add a database vector index until a design review checks encryption and key limits. Database-side search over encrypted embeddings does not work. Storage encryption alone does not give per-user crypto-shredding. An approximate index can also add false accepts. |
| Inference runtime | PyTorch or ONNX Runtime. Use Triton or TorchServe for a GPU pool if needed. | Pin and sign model files. Keep workers off the public internet. |
| Speaker model | Evaluate an ECAPA-TDNN or WavLM-based speaker embedding model, or a vendor API. | Choose by accuracy on your data, license, locale coverage, latency, hardware, and self-host needs. This document does not pick a model or claim an accuracy figure. |
| Challenge speech recognition | A Whisper-class open model or a vendor speech service. | Test digits and prompt words in each locale. Recognition errors raise the false-reject rate. |
| Liveness detection | A dedicated PAD model or vendor service, combined with the spoken challenge. | Evaluate against replay and synthetic attacks. Keep the model updated. It reduces risk; it does not remove it. |
| Responder | A small service with one adapter per target type. | Signed short-lived grants, idempotency, and secrets in a secret manager. |
| Audit | Append-only table or warehouse, or write-once object storage. | Fed by a transactional outbox. Restricted access. Redact at the source. |
| Observability | OpenTelemetry-compatible traces and metrics, with logs and dashboards. | Redact audio, embeddings, prompts, tokens, and template data before export. |
| Deployment | Containers, private networking, infrastructure as code, and signed CI/CD artifacts. | Separate the inference pool from the core app. Test restores and rollback. |

## 13. Glossary

| Term | Meaning in this document |
|---|---|
| Verification (1:1) | The user claims an account, and the system compares the fresh voice with that account's template. |
| Identification (1:N) | The system searches many templates without a claimed account. |
| Speaker embedding | A fixed-length list of numbers made by a model to describe voice character. |
| Voice template | The stored enrollment data, normally encrypted embeddings plus versions and metadata. It is biometric data. |
| MFCC | Mel-frequency cepstral coefficients. A compact set of features from the short-term speech spectrum. |
| Cosine similarity | A number that shows how close two vectors point in the same direction. |
| Calibration | A mapping from a raw similarity score to a probability or likelihood for a specific model and setup. |
| Threshold | The score boundary that separates accept from reject for one action and model version. |
| Challenge | A fresh task that the user must speak, such as random digits. It expires after one use. |
| PAD | Presentation attack detection. A check for replays, synthetic voices, and other false presentations. Also called liveness detection. |
| Spoofing or presentation attack | An attempt to fool the system with a recording, synthetic voice, or other non-genuine presentation. |
| FAR | False accept rate. The share of attempts by different people that the system accepts. |
| FRR | False reject rate. The share of attempts by the real user that the system rejects. |
| EER | Equal error rate. The point where FAR and FRR are equal on one test set. It summarizes a model, not an action policy. |
| APCER | Attack presentation classification error rate. The share of attacks that the liveness check accepts. |
| BPCER | Bona fide presentation classification error rate. The share of real users that the liveness check rejects. |
| FPIR and FNIR | False positive and false negative identification rates for 1:N searches. |
| Orchestrator | The component that runs one session from prompt to decision. |
| Responder | The only component allowed to run the approved action or send its grant. |
| Action grant | A signed, short-lived, single-use approval for one action on one target. |
| Step-up | A request for another factor or method before an action can proceed. |

*End of the architecture baseline. Confirm the open decisions in Section 11.5 before starting Phase 0.*
