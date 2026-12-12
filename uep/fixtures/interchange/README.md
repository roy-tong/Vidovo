# Interchange fixtures

Synthetic project samples for the interoperability engine. They contain no
original footage and no user data. Every sample is created for this repository
and is `OBSERVED` at best; a fixture is not a real host verification.

## Layout

```text
projects/
  premiere/26.3/windows/{empty,basic_cut}/
  resolve/19.0/windows/basic_cut/
  jianying/11.4/windows/basic_cut/
  capcut/5.0/windows/basic_cut/
  insta360/5.0/windows/basic_move/
  fcp7/legacy/basic_cut/
  fcpxml/1.10/basic_cut/
  otio/0.18/basic_cut/
manifests/samples.json
```

`manifests/samples.json` records:

- sample ID, application, version, platform and path;
- SHA-256 and size;
- creation steps and known operations;
- expected track/clip counts;
- authorization: synthetic fixture, no original footage.

## Adding a sample

1. Create the project in the real application on a clean machine.
2. Use a short synthetic clip and a synthetic audio file.
3. Record every operation and save after each step.
4. Add the sample under the version/platform directory.
5. Add its manifest entry and SHA-256.
6. Add an adapter test and an expected canonical summary.
7. Do not add original footage, personal media or third-party project files.

## Evidence

A sample proves that the parser can read that version and platform. It does
not prove that the target application opens, saves and reopens the generated
project. Host receipts belong in `host_evidence` and remain `UNCHECKED` until
recorded.
