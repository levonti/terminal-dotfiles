import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unittest
import yaml

from kube_fixture import install

spec = importlib.util.spec_from_file_location('resolver', Path(__file__).resolve().parents[1] / 'zsh/.config/terminal-dotfiles/kube_environment.py')
resolver = importlib.util.module_from_spec(spec)
spec.loader.exec_module(resolver)


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        install(self.home)
        self.helper = self.home / '.config/terminal-dotfiles/kube-environment'
        self.source = self.home / '.kube/configs/lab/dev/demo.yaml'
        self.source.parent.mkdir(parents=True)
        (self.home / '.kube/kubie.yaml').write_text('configs:\n  include: ["~/.kube/configs/**/*.yaml"]\n')
        self.active = self.home / 'active.yaml'
        self.doc = (
            'current-context: prod:demo\n'
            'contexts: [{name: prod:demo, context: {cluster: c, user: u, namespace: app}}]\n'
            'clusters: [{name: c, cluster: {server: "https://example.invalid"}}]\n'
            'users: [{name: u, user: {token: private-marker}}]\n'
        )
        self.source.write_text(self.doc)
        self.active.write_text(self.doc)
        self.env = dict(HOME=str(self.home), PATH=os.environ['PATH'], KUBIE_ACTIVE='1',
                        KUBECONFIG=str(self.active), KUBIE_KUBECONFIG=str(self.active))

    def helper_output(self, *args, **env):
        result = subprocess.run([self.helper, *args], env=self.env | env, cwd=self.home,
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, '')
        self.assertNotIn('private-marker', result.stdout)
        self.assertNotIn('example.invalid', result.stdout)
        return result.stdout

    def check_error(self, reason, context='', namespace=''):
        state = json.loads(self.helper_output('--json'))
        self.assertEqual(state, dict(environment='?ENV', label='?ENV', color='c1a7d5',
                                     category='?CAT', reason=reason, context=context, namespace=namespace))
        title = context + (' / ' + namespace if namespace else '')
        self.assertEqual(self.helper_output('--state', '--with-category'),
                         f'?ENV\tc1a7d5\t{title}\n?CAT\t{namespace}\n')
        prompt = re.sub(r'\x1b\[[0-9;]*m', '', self.helper_output())
        self.assertEqual(prompt, f'[?ENV] ?CAT {title}'.rstrip())

    def test_broken_or_missing_active_context(self):
        self.active.write_text('contexts: [private-marker\n')
        self.check_error('invalid-configuration')
        self.active.unlink()
        self.check_error('invalid-configuration')
        self.active.write_text(self.doc.replace('current-context: prod:demo', 'current-context: absent'))
        self.check_error('missing-context')
        self.active.write_text('contexts: []\n')
        self.check_error('missing-context')

    def test_non_text_yaml_values_cannot_escape_into_json(self):
        self.active.write_text(self.doc.replace('prod:demo', '[private-marker]'))
        self.check_error('invalid-configuration')
        self.active.write_text(self.doc)
        self.helper.with_name('kube-environments.yaml').write_text(
            'directory_aliases: {dev: 2026-01-01}\n'
            'environments: {2026-01-01: {label: DATE, color: a3be8c}}\n'
        )
        state = json.loads(self.helper_output('--json'))
        self.assertEqual(state['reason'], 'invalid-configuration')
        self.assertEqual((state['label'], state['category']), ('?ENV', 'LAB'))

    def test_namespace_must_be_text_if_present(self):
        for value in ('null', '42', 'false', '[private-marker]', '{token: private-marker}',
                      '2026-01-01', r'"private-marker\tend"'):
            with self.subTest(namespace=value):
                self.active.write_text(self.doc.replace('namespace: app', 'namespace: ' + value))
                self.check_error('invalid-namespace', 'prod:demo')
        for field in ('', ', namespace: ""'):
            with self.subTest(field=field):
                self.active.write_text(self.doc.replace(', namespace: app', field))
                state = json.loads(self.helper_output('--json'))
                self.assertEqual((state['reason'], state['namespace']), ('directory', ''))
                self.assertEqual(self.helper_output('--state', '--with-category'), 'DEV\ta3be8c\tprod:demo\nLAB\t\n')

    def test_source_errors_do_not_disclose_connection_details(self):
        duplicate = self.source.with_name('copy.yaml')
        duplicate.write_text(self.doc)
        self.check_error('ambiguous-source', 'prod:demo', 'app')
        duplicate.unlink()
        self.active.write_text(self.doc.replace('example.invalid', 'other.example.invalid'))
        self.check_error('connection-mismatch', 'prod:demo', 'app')
        self.source.unlink()
        self.check_error('missing-source', 'prod:demo', 'app')

    def test_inactive_and_foreign_configs_stay_silent(self):
        self.active.write_text('contexts: [private-marker\n')
        for override in (dict(KUBIE_ACTIVE=''), dict(KUBECONFIG=''), dict(KUBECONFIG=str(self.source))):
            with self.subTest(override=override):
                for flags in ((), ('--state', '--with-category'), ('--json',)):
                    self.assertEqual(self.helper_output(*flags, **override), '')


class ResolutionTests(unittest.TestCase):
    def test_oidc_refresh_keeps_the_environment(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            source = home / '.kube/configs/lab/dev/fixture.yaml'
            source.parent.mkdir(parents=True)
            (home / '.kube/kubie.yaml').write_text('configs:\n  include: ["~/.kube/configs/**/*.yaml"]\n')
            provider = {'name': 'oidc', 'config': {
                'idp-issuer-url': 'https://issuer.example.invalid', 'client-id': 'fixture',
                'id-token': 'old-id', 'refresh-token': 'old-refresh',
            }}
            doc = {
                'current-context': 'demo',
                'contexts': [{'name': 'demo', 'context': {'cluster': 'c', 'user': 'u'}}],
                'clusters': [{'name': 'c', 'cluster': {'server': 'https://example.invalid'}}],
                'users': [{'name': 'u', 'user': {'auth-provider': provider}}],
            }
            source.write_text(yaml.safe_dump(doc))
            active = home / 'active.yaml'
            provider['config'].update({'id-token': 'new-id', 'refresh-token': 'new-refresh'})
            active.write_text(yaml.safe_dump(doc))
            self.assertEqual(resolver.resolve(home, active)['label'], 'DEV')

            provider['config']['client-id'] = 'different-client'
            active.write_text(yaml.safe_dump(doc))
            self.assertEqual(resolver.resolve(home, active)['reason'], 'connection-mismatch')

    def test_directories_overrides_duplicates_and_changes(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            root = home / '.kube/configs'
            source = root / 'lab/uat/fixture.yaml'
            source.parent.mkdir(parents=True)
            doc = dict(contexts=[dict(name='k3s-dev', context=dict(cluster='c', user='u'))],
                       clusters=[dict(name='c', cluster=dict(server='https://example.invalid'))],
                       users=[dict(name='u', user={})], **{'current-context': 'k3s-dev'})
            source.write_text(yaml.safe_dump(doc))
            active = home / 'active'
            active.write_text(source.read_text())
            (home / '.kube/kubie.yaml').write_text('configs:\n  include: ["~/.kube/configs/**/*.yaml"]\n')
            def labels():
                state = resolver.resolve(home, active)
                return state['environment'], state['category']

            self.assertEqual(labels(), ('uat', 'LAB'))
            duplicate = source.with_name('duplicate.yaml')
            duplicate.write_text(source.read_text())
            self.assertEqual(resolver.resolve(home, active)['reason'], 'ambiguous-source')
            self.assertEqual(labels(), ('?ENV', '?CAT'))
            duplicate.unlink()
            policy = home / '.config/terminal-dotfiles/kube-environments.yaml'
            policy.parent.mkdir(parents=True)
            data = dict(environments={'custom':dict(label='CUSTOM',color='112233')}, overrides=[
                dict(source='lab/uat/fixture.yaml',context='k3s-dev',environment='custom')])
            policy.write_text(yaml.safe_dump(data))
            self.assertEqual(labels(), ('custom', 'LAB'))
            data['overrides'] *= 2
            policy.write_text(yaml.safe_dump(data))
            self.assertEqual(resolver.resolve(home, active)['reason'], 'conflicting-overrides')
            policy.unlink()
            for relative, expected in (
                ('local/prod/fixture.yaml', ('prod', 'LOCAL')),
                ('corp/company/shared.yaml', ('?ENV', 'CORP')),
                ('public/provider/account/prod/fixture.yaml', ('prod', 'PUBLIC')),
                ('other/prod/fixture.yaml', ('?ENV', '?CAT')),
            ):
                with self.subTest(source=relative):
                    destination = root / relative
                    destination.parent.mkdir(parents=True)
                    source.rename(destination)
                    source = destination
                    self.assertEqual(labels(), expected)
            data['overrides'] = [dict(source='other/prod/fixture.yaml', context='k3s-dev', environment='custom')]
            policy.write_text(yaml.safe_dump(data))
            self.assertEqual(labels(), ('custom', '?CAT'))
            doc['clusters'][0]['cluster']['server'] = 'https://different.invalid'
            active.write_text(yaml.safe_dump(doc))
            self.assertEqual(resolver.resolve(home, active)['reason'], 'connection-mismatch')
            self.assertEqual(labels(), ('?ENV', '?CAT'))

    def test_exclusions_aliases_and_invalid_profiles(self):
        with TemporaryDirectory() as temp:
            home = Path(temp)
            source = home / '.kube/configs/corp/company/development/a.yaml'
            source.parent.mkdir(parents=True)
            document = {'current-context': 'arbitrary', 'contexts': [{'name': 'arbitrary', 'context': {'cluster': 'c', 'user': 'u'}}],
                        'clusters': [{'name': 'c', 'cluster': {'server': 'https://example.invalid'}}], 'users': [{'name': 'u', 'user': {}}]}
            source.write_text(yaml.safe_dump(document))
            active = home / 'active'
            active.write_text(source.read_text())
            config = home / '.kube/kubie.yaml'
            config.write_text('configs:\n  include: ["~/.kube/configs/**/*.yaml"]\n')
            policy = home / '.config/terminal-dotfiles/kube-environments.yaml'
            policy.parent.mkdir(parents=True)
            policy.write_text('directory_aliases: {development: dev}\n')
            self.assertEqual(resolver.resolve(home, active)['environment'], 'dev')
            config.write_text('configs:\n  include: ["~/.kube/configs/**/*.yaml"]\n  exclude: ["~/.kube/configs/corp/**/*.yaml"]\n')
            self.assertEqual(resolver.resolve(home, active)['reason'], 'missing-source')
            config.write_text('configs:\n  include: ["~/.kube/configs/**/*.yaml"]\n')
            policy.write_text('environments: {}\nenvironments: {}\n')
            self.assertEqual(resolver.resolve(home, active)['reason'], 'invalid-configuration')
