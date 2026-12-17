# Graph Report - src  (2026-12-17)

## Corpus Check
- cluster-only mode — file stats not available

## Summary
- 1344 nodes · 3771 edges · 84 communities (36 shown, 48 thin omitted)
- Extraction: 90% EXTRACTED · 10% INFERRED · 0% AMBIGUOUS · INFERRED: 368 edges (avg confidence: 0.93)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `2ee8e98c`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- Community 0
- Community 1
- Community 2
- Community 3
- Community 4
- Community 5
- Community 6
- Community 7
- Community 8
- Community 9
- Community 10
- Community 11
- Community 12
- Community 13
- Community 14
- Community 15
- Community 16
- Community 17
- Community 18
- Community 19
- Community 20
- Community 21
- Community 22
- Community 23
- Community 24
- Community 25
- Community 26
- Community 27
- Community 28
- Community 29
- Community 30
- Community 31
- Community 32
- Community 33
- Community 34
- Community 35
- Community 37
- Community 38
- Community 39
- Community 40
- Community 41
- Community 42
- Community 43
- Community 44
- Community 45
- Community 46
- Community 47
- Community 48
- Community 49
- Community 50
- Community 51
- Community 52
- Community 53
- Community 55
- Community 56
- Community 58
- Community 59
- Community 61
- Community 63
- Community 65
- Community 66

## God Nodes (most connected - your core abstractions)
1. `DriverProfile` - 70 edges
2. `revision()` - 67 edges
3. `User` - 62 edges
4. `Vehicle` - 57 edges
5. `DriverVehicleAssignment` - 55 edges
6. `ShiftTests` - 51 edges
7. `Device` - 47 edges
8. `VehicleType` - 45 edges
9. `DrivingSession` - 45 edges
10. `DeviceAPITests` - 43 edges

## Surprising Connections (you probably didn't know these)
- `ShiftForm` --uses--> `DriverVehicleAssignment`  [INFERRED]
  driving/shift_forms.py → vehicles/models.py
- `ShiftForm` --uses--> `Vehicle`  [INFERRED]
  driving/shift_forms.py → vehicles/models.py
- `ShiftTests` --uses--> `DriverProfile`  [INFERRED]
  driving/test_shifts.py → accounts/models.py
- `ShiftTests` --uses--> `User`  [INFERRED]
  driving/test_shifts.py → accounts/models.py
- `ShiftTests` --uses--> `DriverVehicleAssignment`  [INFERRED]
  driving/test_shifts.py → vehicles/models.py

## Import Cycles
- None detected.

## Communities (84 total, 48 thin omitted)

### Community 0 - "Community 0"
Cohesion: 0.06
Nodes (22): require_revision(), revision(), ShiftAudit, Meta, ShiftCorrectionForm, ShiftForm, Meta, attendance() (+14 more)

### Community 1 - "Community 1"
Cohesion: 0.11
Nodes (52): details(), editForm(), button(), detailButton(), field(), heading(), openDialog(), options() (+44 more)

### Community 2 - "Community 2"
Cohesion: 0.06
Nodes (37): normalized_vector(), check_device(), context(), device_endpoint(), decorate(), wrapped(), process_face_request(), reply() (+29 more)

### Community 3 - "Community 3"
Cohesion: 0.03
Nodes (35): Migration, Migration, Migration, Migration, Migration, Migration, Migration, Migration (+27 more)

### Community 4 - "Community 4"
Cohesion: 0.05
Nodes (29): AccountChangeForm, Meta, DriverLicenseAdmin, DriverProfileAdmin, FaceProfileAdmin, UserAdmin, UserCreationForm, Meta (+21 more)

### Community 5 - "Community 5"
Cohesion: 0.08
Nodes (14): deny_driver(), start_session(), select_shift(), AssignmentForm, Meta, VehicleForm, Meta, VehicleTypeForm (+6 more)

### Community 6 - "Community 6"
Cohesion: 0.12
Nodes (27): AppealForm, AppealReviewForm, ViolationReviewForm, Meta, Appeal, Meta, Status, AppealQuerySet (+19 more)

### Community 7 - "Community 7"
Cohesion: 0.11
Nodes (8): process_next_face_job(), extract_embedding(), FaceJobTests, replace_while_uploading(), image(), EmbeddingContractTests, image_file(), UploadTests

### Community 8 - "Community 8"
Cohesion: 0.15
Nodes (17): AIConfigForm, import_configs(), AIConfig, DeviceConnection, DeviceEvent, valid_device_code(), valid_version(), validate_parameters() (+9 more)

### Community 10 - "Community 10"
Cohesion: 0.12
Nodes (6): SessionAPITests, change(), change(), revoke(), DeviceForm, Meta

### Community 11 - "Community 11"
Cohesion: 0.10
Nodes (4): Command, ViolationType, Meta, ViolationTests

### Community 12 - "Community 12"
Cohesion: 0.24
Nodes (4): Vehicle, Status, VehicleType, Category

### Community 13 - "Community 13"
Cohesion: 0.09
Nodes (13): Figure, figure(), para(), run(), table(), p(), table(), code() (+5 more)

### Community 14 - "Community 14"
Cohesion: 0.11
Nodes (13): retry_face_job(), google_site_verification(), admin_required(), wrapped(), bulk_delete(), device_key(), driver_action(), driver_detail() (+5 more)

### Community 15 - "Community 15"
Cohesion: 0.18
Nodes (12): claim_job(), enqueue_face(), still_owned(), Superseded, FaceProcessingImage, FaceProcessingJob, FaceProfile, ApprovalStatus (+4 more)

### Community 16 - "Community 16"
Cohesion: 0.12
Nodes (5): Command, Migration, create_client(), pi_receive(), suback()

### Community 17 - "Community 17"
Cohesion: 0.13
Nodes (3): defaults(), handle_message(), MQTTTests

### Community 18 - "Community 18"
Cohesion: 0.10
Nodes (12): assert, createApp(), fs, path, { test }, vm, assert, fs (+4 more)

### Community 19 - "Community 19"
Cohesion: 0.16
Nodes (6): authenticate_camera(), camera_state(), CameraConsumer, cleanup(), Room, ViewerConsumer

### Community 20 - "Community 20"
Cohesion: 0.11
Nodes (6): DrivingSession, Meta, Status, SessionConstraintTests, driver_overview(), DriverOverviewTests

### Community 21 - "Community 21"
Cohesion: 0.24
Nodes (17): action(), calendar(), correct(), delete(), detail(), edit(), report(), visible() (+9 more)

### Community 23 - "Community 23"
Cohesion: 0.19
Nodes (3): DeviceViolationTests, concurrent(), revoke()

### Community 25 - "Community 25"
Cohesion: 0.21
Nodes (3): ServiceTests, main(), Services

### Community 26 - "Community 26"
Cohesion: 0.12
Nodes (5): DrivingShift, Decision, Meta, AssignmentListingTests, DriverVehicleAssignment

### Community 28 - "Community 28"
Cohesion: 0.20
Nodes (5): Command, WorkerHealth, acquire(), release(), renew()

### Community 29 - "Community 29"
Cohesion: 0.14
Nodes (4): AccountsConfig, DrivingConfig, VehiclesConfig, ViolationsConfig

### Community 32 - "Community 32"
Cohesion: 0.23
Nodes (6): cloud_config(), delete_images(), MediaError, upload_image(), save_license(), play()

### Community 34 - "Community 34"
Cohesion: 0.21
Nodes (5): LicenseForm, Meta, ProfileForm, Meta, VersionedModelForm

### Community 35 - "Community 35"
Cohesion: 0.25
Nodes (3): DriverProfile, ApprovalStatus, refresh_profile_status()

### Community 37 - "Community 37"
Cohesion: 0.18
Nodes (4): build.sh script, main(), start-mqtt.sh script, start.sh script

### Community 41 - "Community 41"
Cohesion: 0.18
Nodes (8): backdrop, backgroundRegions, loadCapacity, menu, mobile, passengerCapacity, sidebar, vehicleType

### Community 43 - "Community 43"
Cohesion: 0.29
Nodes (4): status_badge(), listing(), cells(), display_date()

### Community 45 - "Community 45"
Cohesion: 0.22
Nodes (3): Migration, Migration, Migration

### Community 48 - "Community 48"
Cohesion: 0.36
Nodes (3): DriverLicense, Status, Status

### Community 51 - "Community 51"
Cohesion: 0.33
Nodes (3): MultipleImageField, MultipleImageInput, UploadImageField

### Community 59 - "Community 59"
Cohesion: 1.00
Nodes (3): clearImage(), connect(), stop()

## Knowledge Gaps
- **48 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `User` connect `Community 15` to `Community 0`, `Community 4`, `Community 5`, `Community 7`, `Community 8`, `Community 9`, `Community 10`, `Community 11`, `Community 12`, `Community 14`, `Community 17`, `Community 20`, `Community 22`, `Community 24`, `Community 26`, `Community 31`, `Community 33`, `Community 36`, `Community 40`, `Community 42`, `Community 44`, `Community 49`, `Community 52`?**
  _High betweenness centrality (0.086) - this node is a cross-community bridge._
- **Are the 35 inferred relationships involving `DriverProfile` (e.g. with `process_next_face_job()` and `retry_face_job()`) actually correct?**
  _`DriverProfile` has 35 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 0` be split into smaller, more focused modules?**
  _Cohesion score 0.060674157303370786 - nodes in this community are weakly interconnected._
- **Why does `Device` connect `Community 8` to `Community 0`, `Community 33`, `Community 2`, `Community 36`, `Community 5`, `Community 4`, `Community 38`, `Community 9`, `Community 10`, `Community 12`, `Community 14`, `Community 16`, `Community 17`, `Community 49`, `Community 19`, `Community 22`, `Community 23`, `Community 24`?**
  _High betweenness centrality (0.085) - this node is a cross-community bridge._
- **Are the 30 inferred relationships involving `User` (e.g. with `AccountChangeForm` and `UserCreationForm`) actually correct?**
  _`User` has 30 INFERRED edges - model-reasoned connections that need verification._
- **Should `Community 1` be split into smaller, more focused modules?**
  _Cohesion score 0.10870219813309244 - nodes in this community are weakly interconnected._
- **Why does `DriverProfile` connect `Community 35` to `Community 0`, `Community 2`, `Community 4`, `Community 5`, `Community 7`, `Community 9`, `Community 10`, `Community 11`, `Community 12`, `Community 14`, `Community 15`, `Community 20`, `Community 21`, `Community 22`, `Community 26`, `Community 31`, `Community 33`, `Community 34`, `Community 40`, `Community 43`, `Community 44`, `Community 52`?**
  _High betweenness centrality (0.078) - this node is a cross-community bridge._