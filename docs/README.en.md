# KanaMemory build and verification guide

[Project](../README.md) · [Build commands](../BUILD.md) · [Design and evidence](README.md)

Operations are paused. This guide describes the authorized workflow for a future rebuild. No board, private signing material, developer profile or prior build directory is needed to assemble the public debug version.

## Prepare a clean workspace<!--km:DD74A153D19E0-->

Use native Windows x64, Git, PowerShell and a bootstrap Python with pip. Obtain the selected builder commit and check out the exact app and corelib revisions in its [manifest](../west.yml). Place the three repositories side by side under one empty parent. The relative URLs describe local siblings. A public release must supply the sources or usable retrieval locations.

Check the actual commits and inputs before and after assembly. Use a separate, persistent, short ASCII build root outside every checkout for each workspace. Set KM_BUILD_ROOT explicitly when sharing a machine. Follow the PowerShell examples in [BUILD.md](../BUILD.md) from builder. The bootstrap installs the pinned host environment outside the source tree. Check [the app environment](../../app/config/build_environment.json) for the template, target ABIs, Java, SDK and Gradle requirements.

## Choose a result

- Run check-repo for wrapper checks. Use prepare for runtime resources and the offline core pack. Use verify for a fresh assembly with deeper checks. VERIFIED covers that offline core only.
- The default edition comes from the release configuration. An explicit edition must be a positive integer. Both entry points must reject zero and negative values without falling back.
- Use the desktop stage for a preview. The all stage prepares a fresh batch and builds an Android debug APK. Match its embedded resources with the verified files again. The cached path accepts a matching verification report and requires separately prepared public dependencies.
- Keep the run identifier, input summary, file sizes, hashes, audit results and evidence for each actual target. A desktop preview, a dedicated device experiment and a final signed release have different scopes.

## Distribution<!--km:D22609D55D83B-->

Label the public APK **Android debug build for rebuilding and testing only**. Provide the matching source, complete compliant content pack, build instructions, SHA-256 sidecars, NOTICE and applicable license texts. Include the matching corresponding source ZIP for GPL-2.0-only Ekho recordings when present. Preserve MIT notices and applicable attribution and share-alike terms. Count character mappings and distinct audio files separately.

Every channel excludes private imports and assets without compatible public distribution rights. Public and personal releases require separate approval and acceptance. A personal release requires the final non-debug signed package, matching content, independent review and the full learning path on the designated device. Verify delivery at the destination. Local readback, cloud availability and recipient acceptance are separate results.
