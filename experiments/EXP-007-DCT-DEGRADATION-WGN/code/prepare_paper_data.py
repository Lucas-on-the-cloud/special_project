"""Restore and verify FF++ c23/c40 and FaceShifter from locked local shards."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path, PureWindowsPath
import shutil
import tarfile

from PIL import Image


GROUPS = ('FF-real', 'FF-DF', 'FF-F2F', 'FF-FS', 'FF-NT', 'FF-FSh')
SPLITS = {'train': 720, 'val': 140, 'test': 140}


def sha256(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def collect(manifest):
    data = json.loads(manifest.read_text(encoding='utf-8'))['FaceForensics++']
    names = set()
    totals = {}
    for quality in ('c23', 'c40'):
        for group in GROUPS:
            members = set()
            for split, video_count in SPLITS.items():
                videos = data[group][split][quality]
                if len(videos) != video_count:
                    raise ValueError(f'{group} {quality} {split} has {len(videos)} videos, expected {video_count}')
                for video in videos.values():
                    count = 40 if group == 'FF-real' else 10
                    if len(video['frames']) != count:
                        raise ValueError(f'Unexpected frame count in {group} {quality} {split}')
                    for rel in video['frames']:
                        path = PureWindowsPath(rel)
                        if path.parts[:3] != ('FaceForensics++-official-processed', group, quality) or '..' in path.parts:
                            raise ValueError(f'Unexpected path in the locked manifest: {rel}')
                        member = path.as_posix()
                        if member in names:
                            raise ValueError(f'Duplicate crop in the locked manifest: {rel}')
                        names.add(member)
                        members.add(member)
            totals[f'{group} {quality}'] = len(members)
    return names, totals


def restore(names, data_root, archives):
    missing = {name for name in names if not (data_root / name).is_file()}
    print(f'DATA_RESTORE {len(names) - len(missing):,}/{len(names):,} crops present', flush=True)
    for archive in archives:
        if not missing:
            break
        with tarfile.open(archive, mode='r:') as stream:
            for entry in stream:
                if entry.name not in missing:
                    continue
                if not entry.isfile() or entry.size <= 0:
                    raise ValueError(f'Invalid crop in {archive.name}: {entry.name}')
                destination = data_root / entry.name
                destination.parent.mkdir(parents=True, exist_ok=True)
                partial = destination.with_suffix('.partial')
                with stream.extractfile(entry) as src, partial.open('wb') as dst:
                    shutil.copyfileobj(src, dst)
                partial.replace(destination)
                missing.remove(entry.name)
                if len(missing) % 10000 == 0:
                    print(f'DATA_RESTORE {len(names) - len(missing):,}/{len(names):,} crops', flush=True)
                if not missing:
                    break
    if missing:
        raise FileNotFoundError(f'Backup lacks {len(missing):,} crops, including {min(missing)}')


def decode(path):
    try:
        with Image.open(path) as crop:
            crop.load()
            if min(crop.size) < 8:
                raise ValueError(f'Invalid image dimensions: {crop.size}')
    except (OSError, ValueError) as exc:
        raise ValueError(f'Cannot decode {path}: {exc}') from exc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--data-root', required=True, type=Path)
    parser.add_argument('--archive-root', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    args.data_root.mkdir(parents=True, exist_ok=True)

    names, totals = collect(args.manifest)
    archive_hashes = {}
    archives = []
    for line in (args.archive_root / 'SHA256SUMS.txt').read_text().splitlines():
        expected, rel = line.split(maxsplit=1)
        if not rel.startswith('shards/ffpp/'):
            continue
        archive = args.archive_root / rel
        if sha256(archive) != expected:
            raise ValueError(f'Archive failed its SHA-256 check: {archive}')
        archive_hashes[archive.name] = expected
        archives.append(archive)
        print(f'ARCHIVE_VERIFIED {archive.name}', flush=True)
    if not archives:
        raise ValueError('No FF++ shards were listed in SHA256SUMS.txt')
    restore(names, args.data_root, archives)

    paths = sorted(names)
    with ThreadPoolExecutor(max_workers=8) as pool:
        for start in range(0, len(paths), 5000):
            chunk = paths[start:start + 5000]
            for _ in pool.map(decode, (args.data_root / rel for rel in chunk)):
                pass
            decoded = start + len(chunk)
            if decoded % 20000 == 0 or decoded == len(paths):
                print(f'DATA_DECODE {decoded:,}/{len(paths):,} crops', flush=True)

    result = {'manifest_sha256': sha256(args.manifest), 'data_root': str(args.data_root.resolve()),
              'decoded_frames': len(paths), 'groups': totals, 'archive_sha256': archive_hashes}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    temporary.replace(args.output)
    print(f'DATA_READY {len(paths):,} crops {args.output}', flush=True)


if __name__ == '__main__':
    main()
