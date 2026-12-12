"""Exercise release coupling without fetching anything from upstream."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import update_sources as update


class Sources(unittest.TestCase):
    def test_sort_versions_numerically_and_exclude_non_release_tags(self):
        tags = ['3.9.0-ogc1', '3.10.0-ogc2', '3.10.0-ogc10', '3.11.0-ogc1-rc1', '4.0.0']
        listing = '\n'.join('a' * 40 + '\trefs/tags/' + tag for tag in tags)
        self.assertEqual(update.latest(listing), '3.10.0-ogc10')
        with self.assertRaises(ValueError):
            update.latest('')

    def test_nvidia_version_url_filename_and_digest_move_together(self):
        source = (update.ELEMENTS / update.NVIDIA).read_text()
        result = update.nvidia(source, '999.01.12', 'a' * 64)
        self.assertIn('Linux-x86_64/999.01.12/NVIDIA-Linux-x86_64-999.01.12.run', result)
        self.assertIn('filename: NVIDIA-Linux-x86_64-999.01.12.run', result)
        self.assertIn('ref: ' + 'a' * 64, result)
        self.assertEqual(result.split('config:\n')[-1], source.split('config:\n')[-1])
        with self.assertRaises(ValueError):
            update.nvidia(source, '1.0', 'not a checksum')

    def test_failed_fetch_restores_original_source(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(update, 'ELEMENTS', Path(tmp)), \
                patch.object(update, 'bst', side_effect=RuntimeError('fetch failed')):
            path = Path(tmp, 'fixture.bst')
            path.write_text('original')
            with self.assertRaises(RuntimeError):
                update.fetch_update(path.name, 'updated')
            self.assertEqual(path.read_text(), 'original')

    def test_submodules_and_wraps_are_pinned_to_one_commit(self):
        source = (update.ELEMENTS / update.GAMESCOPE).read_text()
        tag, commit = update.field(source, update.MAIN, 'Gamescope')
        tree = []
        files = {commit + ':.gitmodules': ''}
        for path, url, _ in update.MODULE.findall(source):
            tree.append('160000 commit ' + 'd' * 40 + '\t' + path)
            files[commit + ':.gitmodules'] += (f'[submodule "{path}"]\npath = {path}\n'
                                                f'url = {update.upstream(url)}.git\n')
        for url, _, name in update.WRAP.findall(source):
            files[f'{commit}:subprojects/{name}.wrap'] = (f'[wrap-git]\ndirectory = {name}\n'
                f'url = {update.upstream(url)}.git\nrevision = ' + 'c' * 40)

        def read(*args):
            if args[2] == 'rev-parse':
                return commit
            if args[2] == 'ls-tree':
                self.assertEqual(args[-1], commit)
                return '\n'.join(tree)
            return files[args[-1]]

        with patch.object(update, 'git', side_effect=read):
            updated = update.gamescope(source, tag, '.')
            self.assertEqual(updated.count('ref: ' + 'd' * 40), len(tree))
            self.assertEqual(updated.count('ref: ' + 'c' * 40), 2)
            files[f'{commit}:subprojects/glm.wrap'] = files[f'{commit}:subprojects/glm.wrap'].replace('github.com', 'other.org')
            with self.assertRaisesRegex(ValueError, 'glm.wrap'):
                update.gamescope(source, tag, '.')
            tree.pop()
            with self.assertRaisesRegex(ValueError, 'submodule set'):
                update.gamescope(source, tag, '.')
        with patch.object(update, 'git', return_value='e' * 40):
            with self.assertRaisesRegex(ValueError, 'moved'):
                update.gamescope(source, tag, '.')
