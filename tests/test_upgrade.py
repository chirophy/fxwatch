from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch, call

from scripts import upgrade as u


class UpgradeTests(unittest.TestCase):
    def test_latest_tracks_tag_but_verifies_numeric_version(self):
        with patch.object(u.subprocess,'run') as run, patch.object(u,'docker',side_effect=['id','1.3.3','id','latest']):
            self.assertEqual(u.prepare_image('latest','id','chirophy/fxwatch:stable'), ('id','1.3.3'))
            run.assert_called_once_with(['docker','pull','chirophy/fxwatch:latest'],check=True)
            with self.assertRaises(RuntimeError):
                u.prepare_image('latest','id')

    def test_pull_without_source(self):
        with patch.object(u.subprocess,'run') as run, patch.object(u,'docker',side_effect=['new','1.3.3']):
            self.assertEqual(u.prepare_image('1.3.3','old'), ('new','1.3.3'))
            run.assert_called_once_with(['docker','pull','chirophy/fxwatch:1.3.3'],check=True)

    def test_same_image_and_wrong_tag(self):
        with patch.object(u.subprocess,'run'), patch.object(u,'docker',side_effect=['old','1.3.3','new','1.3.2']):
            self.assertEqual(u.prepare_image('1.3.3','old','chirophy/fxwatch:1.3.3'), (None,'1.3.3'))
            with self.assertRaises(RuntimeError):
                u.prepare_image('1.3.3','old')

    def test_stable_recreates_even_for_same_id_when_reference_changes(self):
        with patch.object(u.subprocess,'run'), patch.object(u,'docker',side_effect=['id','1.3.3']*2):
            self.assertEqual(u.prepare_image('stable','id','id'), ('id','1.3.3'))
            self.assertEqual(u.prepare_image('stable','id','chirophy/fxwatch:stable'), (None,'1.3.3'))

    def test_backup_and_switch(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root)
            def fake(*args):
                if args[0] == 'cp':
                    dest = Path(args[-1])
                    dest.mkdir()
                    (dest/'config.toml').write_text('enabled=true')
                    with closing(sqlite3.connect(dest/'fxwatch.sqlite3')) as db:
                        db.execute('CREATE TABLE observations(id, fetched_at)')
                        db.execute("INSERT INTO observations VALUES(42,'old')")
                        db.commit()
            state = {'State': {'Running': True, 'Health': {'Status': 'healthy'}}}
            with patch.object(u,'docker',side_effect=fake) as docker, patch.object(u,'inspect',return_value=state):
                u.switch('old','new',folder,'1.3.3')
                self.assertEqual([c[0][0] for c in docker.call_args_list],
                                 ['stop','cp','rename','rename','start','exec'])
                self.assertEqual(docker.call_args[0][-1], '[42, "old"]')

    def test_failed_start_restores_old(self):
        with patch.object(u,'docker') as docker, patch.object(u,'backup',return_value=None), \
             patch.object(u,'inspect',return_value={'Name':'/saved','State':{'Running':False}}):
            with self.assertRaises(RuntimeError):
                u.switch('old','new',Path('saved'),'1.3.3')
            self.assertEqual(docker.call_args_list[-4:], [
                call('stop','-t','90','new'),call('rename','new','fxwatch-failed-saved'),
                call('rename','old','fxwatch'),call('start','old')])

    def test_backup_failure_never_starts_new(self):
        with patch.object(u,'docker') as docker, patch.object(u,'backup',side_effect=OSError), \
             patch.object(u,'inspect',return_value={'Name':'/fxwatch'}):
            with self.assertRaises(OSError):
                u.switch('old','new',Path('saved'),'1.3.3')
            self.assertNotIn(call('start','new'),docker.call_args_list)
            self.assertEqual(docker.call_args,call('start','old'))
