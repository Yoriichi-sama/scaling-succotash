import copy
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
from studio.estimates import (CATEGORIES, analysis_fingerprint, build_report, ensure_reports,
                              parse_analysis, report_files, report_html, validate_analysis,
                              validate_measurements, write_report)
from studio.estimates import (parse_material_observation, parse_finish, geometry_fingerprint,
                              GEOMETRY_CHECKS, validate_geometry, scale_summary)
from studio.storage import atomic_json
from studio.scale import scale_fingerprint, estimate_scale
from studio.report_runtime import ERROR_MESSAGES, ReportError, error_code, validated_reply
from test_scale import scale_observation


def observation():
    return {'front_view_usable': True, 'geometry_matches_original': True, 'confidence': 'low',
            'percentages': dict(zip(CATEGORIES, [8, 4, 18, 40, 12, 3, 5, 8, 2])),
            'notes': ['Some finish identities are ambiguous.']}


def finish_observation():
    value = observation()
    value.pop('geometry_matches_original')
    return value


def geometry_observation():
    return {'checks': dict.fromkeys(GEOMETRY_CHECKS, 'match'),
            'notes': ['The building outline and openings match; new finishes are expected.']}


def cache_observations(project):
    atomic_json(project/'state/scale_analysis.json',
                {'fingerprint': scale_fingerprint(project), 'analysis': scale_observation()})
    for option in (1, 2):
        atomic_json(project/'state'/f'materials_{option}_analysis.json',
                    {'fingerprint': analysis_fingerprint(project, option), 'analysis': finish_observation()})
        atomic_json(project/'state'/f'geometry_{option}_analysis.json',
                    {'fingerprint': geometry_fingerprint(project, option), 'analysis': geometry_observation()})


class EstimateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name)
        for option in (1, 2):
            Image.new('RGB', (100, 100), (option*40, 80, 90)).save(self.project/f'option_{option}.png')
        Image.new('RGB', (100, 100), 'white').save(self.project/'original.png')
        self.backend = Mock()
        self.backend.idle.return_value = True

    def tearDown(self):
        self.temp.cleanup()

    def test_feet_areas_exclude_voids_and_unclear_and_only_cladding_gets_waste(self):
        report = build_report(observation(), {'width':40,'height':30,'unit':'ft','waste_percent':10}, 1, 'abc')
        rows = {row['key']:row for row in report['rows']}
        self.assertEqual(rows['wood']['area_ft2'],96)
        self.assertEqual(rows['marble']['area_ft2'],48)
        self.assertEqual(rows['wood']['with_waste_ft2'],105.6)
        self.assertEqual(rows['paint']['area_ft2'],480)
        self.assertIsNone(rows['paint']['with_waste_ft2'])
        self.assertIsNone(rows['openings']['area_m2'])
        self.assertIsNone(rows['unclassified']['area_m2'])
        self.assertAlmostEqual(report['gross_front_area_m2'],111.48,places=2)
        self.assertTrue(any('incomplete' in note for note in report['notes']))

    def test_metre_conversion_and_zero_waste(self):
        report = build_report(observation(), {'width':10,'height':8,'unit':'m','waste_percent':0}, 2, 'abc')
        self.assertEqual(report['rows'][0]['area_m2'],6.4)
        self.assertEqual(report['rows'][0]['with_waste_m2'],6.4)
        self.assertEqual(report['gross_front_area_m2'],80)

    def test_missing_dimensions_or_unsuitable_front_never_fabricates_area(self):
        for analysis, dims in ((observation(), {}), ({**observation(),'front_view_usable':False},{'width':20,'height':30})):
            report = build_report(analysis, dims, 1, 'abc')
            self.assertFalse(report['area_available'])
            self.assertTrue(all(row['area_m2'] is None for row in report['rows']))
            self.assertIsNone(report['gross_front_area_m2'])

    def test_bad_dimensions_rejected(self):
        for value in ({'width':20},{'width':-1,'height':30},{'width':True,'height':30},
                      {'width':float('nan'),'height':30},{'unit':'inch'}, {'waste_percent':51}, {'path':'/tmp'}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_measurements(value)

    def test_malformed_or_invented_model_fields_rejected(self):
        for mutate in (lambda x:x['percentages'].update(wood=150),lambda x:x['percentages'].update(wood=float('nan')),
                       lambda x:x['percentages'].pop('acp'),lambda x:x.update(cost=100),
                       lambda x:x.update(front_view_usable='true'),lambda x:x.update(confidence='high')):
            value=observation();mutate(value)
            with self.assertRaises(ValueError):validate_analysis(value)
        self.assertEqual(parse_analysis('```json\n'+json.dumps(observation())+'\n```')['percentages']['wood'],8)
        with self.assertRaises(ValueError):parse_analysis('not JSON')

    def test_observed_wood_is_not_clamped_to_the_design_prompt_quota(self):
        value=observation();value['percentages'].update(wood=40,paint=8)
        self.assertEqual(validate_analysis(value)['percentages']['wood'],40)

    def test_rounding_tolerance_does_not_mask_large_total_error(self):
        value=observation();value['percentages']['wood']=8.5
        self.assertAlmostEqual(sum(validate_analysis(value)['percentages'].values()),100)
        value['percentages']['wood']=15
        with self.assertRaises(ValueError):validate_analysis(value)

    def test_saved_observations_ignore_legacy_dimensions_and_recalculate_waste_without_gpu(self):
        cache_observations(self.project)
        atomic_json(self.project/'estimate_settings.json',{'width':40,'height':30,'unit':'ft'})
        with patch('studio.estimates.subprocess.run',side_effect=AssertionError('No model needed')):
            self.assertTrue(ensure_reports(self.project,self.backend))
            atomic_json(self.project/'estimate_settings.json',{'width':80,'height':30,'unit':'ft','waste_percent':20})
            self.assertTrue(ensure_reports(self.project,self.backend))
        self.backend.release.assert_not_called()
        report=json.loads((self.project/'materials_1.json').read_text())
        self.assertEqual(report['rows'][0]['area_m2_range'],[4.42,14.6])
        self.assertEqual(report['rows'][0]['with_waste_m2_range'],[5.31,17.52])
        self.assertIsNone(report['measurements']['width'])
        self.assertEqual(report['scale_mode'],'automatic')
        self.assertEqual(len(report_files(self.project)),7)

    def test_original_change_invalidates_scale_and_structure_but_reuses_final_materials(self):
        from scripts.analyze_materials import pending_tasks
        cache_observations(self.project)
        self.assertEqual(pending_tasks(self.project), [])
        Image.new('RGB',(100,100),'blue').save(self.project/'original.png')
        self.assertEqual([task[0] for task in pending_tasks(self.project)],
                         ['scale_analysis.json','geometry_1_analysis.json','geometry_2_analysis.json'])
        with patch.dict('os.environ',{'QWEN_VL_PYTHON':'/not/installed/python'}):
            self.assertFalse(ensure_reports(self.project,self.backend))
        self.assertEqual(report_files(self.project),[])

    def test_scale_structure_and_materials_use_separate_image_contexts(self):
        from scripts.analyze_materials import pending_tasks
        tasks=pending_tasks(self.project)
        self.assertEqual([p.name for p in tasks[0][1]],['original.png'])
        for option, task in enumerate(tasks[1:3],1):
            self.assertEqual([p.name for p in task[1]],['original.png',f'option_{option}.png'])
        for option, task in enumerate(tasks[3:],1):
            self.assertEqual([p.name for p in task[1]],[f'option_{option}.png'])
        cache_observations(self.project)
        (self.project/'state/materials_2_analysis.json').unlink()
        self.assertEqual([task[0] for task in pending_tasks(self.project)],['materials_2_analysis.json'])

    def test_automatic_ranges_propagate_scale_and_exclude_openings(self):
        scale=estimate_scale(scale_observation())
        report=build_report(observation(),{'waste_percent':10},1,'abc',scale=scale)
        self.assertEqual(report['gross_front_area_m2_range'],[55.3,182.48])
        self.assertEqual(report['rows'][0]['area_m2_range'],[4.42,14.6])
        self.assertEqual(report['rows'][0]['with_waste_m2_range'],[4.87,16.06])
        self.assertEqual(report['rows'][0]['area_ft2_range'],[47.62, 157.13])
        for row in report['rows'][-2:]:self.assertIsNone(row['area_m2_range'])
        self.assertIsNone(report['rows'][3]['with_waste_m2_range'])
        self.assertEqual(report['confidence'],'low')
        self.assertIn('Original photo',report_html(report))
        self.assertIn('assumed 0.9–1.2 m',report_html(report))

    def test_no_scale_or_changed_geometry_withholds_quantities_despite_legacy_dimensions(self):
        scale=estimate_scale(scale_observation())
        for analysis, value in (({**observation(),'geometry_matches_original':False},scale),
                                ({**observation(),'front_view_usable':False},scale),
                                (observation(),{**scale,'available':False})):
            report=build_report(analysis,{'width':40,'height':30},1,'abc',scale=value)
            self.assertFalse(report['area_available'])
            self.assertIsNone(report['gross_front_area_m2_range'])
            self.assertTrue(all(row['area_m2'] is None and row['area_m2_range'] is None for row in report['rows']))

    def test_changed_final_image_invalidates_observation_cache(self):
        from scripts.analyze_materials import pending_tasks
        cache_observations(self.project)
        Image.new('RGB',(100,100),'red').save(self.project/'option_1.png')
        self.assertEqual([task[0] for task in pending_tasks(self.project)],
                         ['geometry_1_analysis.json','materials_1_analysis.json'])
        with patch.dict('os.environ',{'QWEN_VL_PYTHON':'/not/installed/python'}):
            self.assertFalse(ensure_reports(self.project,self.backend))
        self.assertEqual(report_files(self.project),[])
        self.assertEqual(json.loads((self.project/'material_report_state.json').read_text())['status'],'failed')

    def test_gpu_is_released_before_worker_and_report_failure_keeps_images(self):
        events=[]
        self.backend.release.side_effect=lambda:events.append('unload')
        def worker(*args,**kwargs):
            events.append('vl');cache_observations(self.project)
            return Mock(returncode=0)
        with patch.dict('os.environ',{'QWEN_VL_PYTHON':__import__('sys').executable}), patch('studio.estimates.subprocess.run',side_effect=worker):
            self.assertTrue(ensure_reports(self.project,self.backend))
        self.assertEqual(events,['unload','vl'])
        (self.project/'state/materials_1_analysis.json').unlink()
        with patch.dict('os.environ',{'QWEN_VL_PYTHON':__import__('sys').executable}), patch('studio.estimates.subprocess.run',side_effect=subprocess.TimeoutExpired('test',1)):
            self.assertFalse(ensure_reports(self.project,self.backend))
        self.assertTrue((self.project/'option_1.png').is_file())
        self.assertEqual(report_files(self.project),[])

    def test_reference_text_is_escaped_in_html_and_inert_in_csv(self):
        import csv
        scale=estimate_scale(scale_observation())
        scale['references'][0]['object']='=CMD()'
        scale['references'][0]['reason']='<script>alert(1)</script>'
        report=build_report(observation(),{},1,'abc',scale=scale)
        write_report(self.project,report)
        self.assertNotIn('<script>',(self.project/'materials_1.html').read_text())
        with (self.project/'materials_1.csv').open() as source:
            cells=[cell for row in csv.reader(source) for cell in row]
        self.assertIn('Object: =CMD()',cells)
        self.assertNotIn('=CMD()',cells)

    def test_invalid_reply_retries_once_and_keeps_strict_validation(self):
        replies = Mock(side_effect=['not JSON', json.dumps(observation())])
        result = validated_reply(replies, parse_analysis, 'Observe the images.', self.project, 'materials_1_analysis.json')
        self.assertEqual(result['percentages']['wood'], 8)
        self.assertEqual(replies.call_count, 2)
        self.assertIn('previous response', replies.call_args.args[0])
        self.assertEqual((self.project/'state/materials_1_analysis_attempt_1.txt').read_text(), 'not JSON')
        bad = observation(); bad['percentages']['wood'] = 90
        with self.assertRaises(ReportError) as caught:
            validated_reply(Mock(return_value=json.dumps(bad)), parse_analysis, 'Observe.', self.project, 'materials_2_analysis.json')
        self.assertEqual(caught.exception.code, 'invalid_response')

    def test_relative_areas_do_not_require_model_to_do_percentage_arithmetic(self):
        value = observation()
        value['coverage_weights'] = value.pop('percentages')
        value['coverage_weights'].update(wood=18)  # All categories now total 110.
        analysis = parse_material_observation(json.dumps(value))
        self.assertAlmostEqual(sum(analysis['percentages'].values()), 100)
        self.assertAlmostEqual(analysis['percentages']['wood'], 18 / 110 * 100)
        self.assertAlmostEqual(analysis['percentages']['wood'] / analysis['percentages']['paint'], 18 / 40)
        report = build_report(analysis, {}, 1, 'abc')
        self.assertEqual(sum(round(row['coverage_percent'] * 10) for row in report['rows']), 1000)

    def test_relative_areas_keep_absent_materials_zero_and_reject_invalid_observations(self):
        value = observation()
        value['coverage_weights'] = value.pop('percentages')
        value['coverage_weights'].update(wood=0, marble=0)
        result = parse_material_observation(json.dumps(value))
        self.assertEqual(result['percentages']['wood'], 0)
        self.assertEqual(result['percentages']['marble'], 0)
        for bad in (dict.fromkeys(CATEGORIES, 0), {**value['coverage_weights'], 'wood': -1},
                    {**value['coverage_weights'], 'wood': True},
                    {**value['coverage_weights'], 'wood': float('nan')},
                    {key: val for key, val in value['coverage_weights'].items() if key != 'glass'}):
            with self.assertRaises(ValueError):
                parse_material_observation(json.dumps({**value, 'coverage_weights': bad}))
        with self.assertRaises(ValueError):
            parse_material_observation(json.dumps(observation()))  # Not silently reinterpreted as weights.

    def test_material_retry_reuses_validated_scale(self):
        from scripts.analyze_materials import pending_tasks
        cache_observations(self.project)
        for option in (1, 2):
            atomic_json(self.project/f'state/materials_{option}_analysis.json',
                        {'fingerprint': 'older-material-prompt', 'analysis': observation()})
        tasks = pending_tasks(self.project)
        self.assertEqual([task[0] for task in tasks], ['materials_1_analysis.json', 'materials_2_analysis.json'])
        self.assertTrue(all(task[-1] is parse_finish for task in tasks))

    def test_recovery_publishes_both_reports_from_non_totaling_relative_observations(self):
        from scripts.analyze_materials import pending_tasks
        from studio.storage import digest
        atomic_json(self.project/'state/scale_analysis.json',
                    {'fingerprint': scale_fingerprint(self.project), 'analysis': scale_observation()})
        before = [digest(self.project/f'option_{i}.png') for i in (1, 2)]
        # Existing projects can have valid scale but the old combined request blocked areas.
        for option in (1, 2):
            old = {**observation(), 'geometry_matches_original': False}
            atomic_json(self.project/'state'/f'materials_{option}_analysis.json',
                        {'fingerprint': 'previous-combined-prompt', 'analysis': old})
            write_report(self.project, build_report(old, {}, option, before[option-1],
                                                   scale=estimate_scale(scale_observation())))
        value = finish_observation(); value['coverage_weights'] = value.pop('percentages')
        value['coverage_weights']['paint'] = 50  # 110 relative units, not percentages.
        def worker(*args, **kwargs):
            tasks = pending_tasks(self.project)
            self.assertEqual(len(tasks), 4)  # Two structure + two material calls; saved scale is reused.
            for name, images, prompt, fingerprint, parse in tasks:
                response = geometry_observation() if name.startswith('geometry_') else value
                analysis = validated_reply(lambda _: json.dumps(response), parse, prompt, self.project, name)
                atomic_json(self.project/'state'/name, {'fingerprint': fingerprint, 'analysis': analysis})
            return Mock(returncode=0)
        with patch.dict('os.environ', {'QWEN_VL_PYTHON': __import__('sys').executable}), patch('studio.estimates.subprocess.run', side_effect=worker):
            self.assertTrue(ensure_reports(self.project, self.backend))
        self.assertEqual(len(report_files(self.project)), 7)
        self.assertEqual(before, [digest(self.project/f'option_{i}.png') for i in (1, 2)])
        for option in (1, 2):
            report = json.loads((self.project/f'materials_{option}.json').read_text())
            self.assertEqual(sum(round(row['coverage_percent']*10) for row in report['rows']), 1000)
            self.assertTrue(report['area_available'])
            self.assertEqual(report['geometry_check']['checks'], geometry_observation()['checks'])
        self.assertFalse(any('attempt' in name for name in report_files(self.project)))

    def test_new_finishes_do_not_prevent_area_when_separate_structure_check_matches(self):
        value = finish_observation()
        value['percentages'] = dict(zip(CATEGORIES, [10, 0, 0, 0, 0, 0, 0, 60, 30]))
        value['notes'] = ['New wood panels and finished surfaces replace the raw concrete.']
        scale = estimate_scale(scale_observation())
        scale.update(width_m_range=[5.6,10.5], height_m_range=[5.12,8.64])
        report = build_report(value, {'waste_percent':10}, 1, 'abc', scale=scale, geometry=geometry_observation())
        self.assertTrue(report['area_available'])
        self.assertEqual(report['gross_front_area_m2_range'], [28.67,90.72])
        self.assertEqual(report['rows'][0]['area_m2_range'], [2.87,9.07])
        self.assertEqual(report['rows'][0]['with_waste_m2_range'], [3.15,9.98])
        self.assertEqual(report['area_unavailable_reasons'], [])
        self.assertTrue(report['view_checks']['geometry_matches_original'])

    def test_real_structure_changes_uncertainty_and_unusable_front_still_withhold_area(self):
        scale = estimate_scale(scale_observation())
        for state in ('changed','uncertain'):
            check = geometry_observation(); check['checks']['major_openings'] = state
            report = build_report(finish_observation(), {}, 1, 'abc', scale=scale, geometry=check)
            self.assertFalse(report['area_available'])
            self.assertTrue(all(row['area_m2_range'] is None for row in report['rows']))
            self.assertIn('major door/window openings', report['area_unavailable_reasons'][0])
            self.assertIn(state, scale_summary(report))
        report = build_report({**finish_observation(), 'front_view_usable':False}, {}, 1, 'abc', scale=scale, geometry=geometry_observation())
        self.assertFalse(report['area_available'])
        self.assertIn('front surface', report['area_unavailable_reasons'][0])

    def test_structure_check_requires_all_flags_and_rejects_material_geometry_flag(self):
        for invalid in ({'checks':{},'notes':['No evidence']},
                        {'checks':dict.fromkeys(GEOMETRY_CHECKS,True),'notes':['Wrong types']},
                        {'checks':dict.fromkeys(GEOMETRY_CHECKS,'match'),'notes':[]}):
            with self.assertRaises(ValueError):validate_geometry(invalid)
        value=finish_observation();value['coverage_weights']=value.pop('percentages')
        self.assertNotIn('geometry_matches_original', parse_finish(json.dumps(value)))
        value['geometry_matches_original']=True
        with self.assertRaises(ValueError):parse_finish(json.dumps(value))

    def test_partial_scale_reports_available_dimension_and_specific_missing_axis(self):
        scale_input = scale_observation()
        scale_input['references'] = [ref for ref in scale_input['references'] if ref['axis'] == 'width']
        scale = estimate_scale(scale_input)
        report = build_report(finish_observation(), {}, 1, 'abc', scale=scale, geometry=geometry_observation())
        self.assertFalse(report['area_available'])
        self.assertTrue(scale['width_m_range'])
        self.assertIn('height unavailable', scale_summary(report))
        self.assertIn('No usable height reference', report_html(report))
        write_report(self.project, report)
        self.assertIn('No usable height reference', (self.project/'materials_1.csv').read_text())

    def test_saved_structure_mismatch_completes_with_reason_and_never_releases_false_areas(self):
        cache_observations(self.project)
        geometry = geometry_observation()
        geometry['checks']['floor_count'] = 'changed'
        geometry['notes'] = ['One additional floor appears in the final design.']
        atomic_json(self.project/'state/geometry_2_analysis.json',
                    {'fingerprint':geometry_fingerprint(self.project, 2), 'analysis':geometry})
        with patch('studio.estimates.subprocess.run', side_effect=AssertionError('No model needed')):
            self.assertTrue(ensure_reports(self.project, self.backend))
        first = json.loads((self.project/'materials_1.json').read_text())
        second = json.loads((self.project/'materials_2.json').read_text())
        self.assertTrue(first['area_available'])
        self.assertFalse(second['area_available'])
        self.assertIn('number of floors', second['area_unavailable_reasons'][0])
        self.assertTrue(all(row['area_m2'] is None for row in second['rows']))
        self.assertEqual(len(report_files(self.project)), 7)

    def test_generation_failure_is_not_retried_as_invalid_json(self):
        generate = Mock(side_effect=RuntimeError('CUDA out of memory'))
        with self.assertRaises(RuntimeError):
            validated_reply(generate, parse_analysis, 'Observe.', self.project, 'scale_analysis.json')
        self.assertEqual(generate.call_count, 1)

    def test_report_diagnostics_are_actionable_and_do_not_expose_raw_exceptions(self):
        cases = [(RuntimeError('CUDA out of memory: /private/path token=secret'), 'gpu_memory'),
                 (ModuleNotFoundError('secret module path'), 'runtime_dependency'),
                 (ReportError('model_missing'), 'model_missing'),
                 (ValueError('private model text'), 'worker_failed')]
        for exc, code in cases:
            self.assertEqual(error_code(exc), code)
            self.assertNotIn('secret', ERROR_MESSAGES[code])

    def test_worker_error_belongs_to_current_run_and_only_fixed_text_is_shown(self):
        def worker(*args, **kwargs):
            atomic_json(self.project/'state/report_worker_error.json',
                        {'run_id': kwargs['env']['STUDIO_REPORT_RUN_ID'], 'code': 'gpu_memory', 'raw': 'private'})
            return Mock(returncode=1)
        with patch.dict('os.environ', {'QWEN_VL_PYTHON': __import__('sys').executable}), patch('studio.estimates.subprocess.run', side_effect=worker):
            self.assertFalse(ensure_reports(self.project, self.backend))
        error = json.loads((self.project/'material_report_state.json').read_text())['error']
        self.assertIn('out of GPU memory', error)
        self.assertNotIn('private', error)
        self.assertTrue((self.project/'option_1.png').is_file())
        with patch.dict('os.environ', {'QWEN_VL_PYTHON': __import__('sys').executable}), patch('studio.estimates.subprocess.run', return_value=Mock(returncode=1)):
            self.assertFalse(ensure_reports(self.project, self.backend))
        error = json.loads((self.project/'material_report_state.json').read_text())['error']
        self.assertNotIn('out of GPU memory', error)
        self.assertIn('Worker exit 1', error)

    def test_killed_worker_reports_possible_ram_issue_without_reusing_stale_diagnosis(self):
        with patch.dict('os.environ', {'QWEN_VL_PYTHON': __import__('sys').executable}), patch('studio.estimates.subprocess.run', return_value=Mock(returncode=-9)):
            self.assertFalse(ensure_reports(self.project, self.backend))
        error = json.loads((self.project/'material_report_state.json').read_text())['error']
        self.assertIn('possibly because Pod RAM', error)
        self.assertEqual(report_files(self.project), [])

    def test_client_html_escapes_model_text_and_csv_does_not_include_model_instructions(self):
        value=observation();value['notes']=['<script>alert(1)</script>', '=CMD()']
        report=build_report(value,{},1,'abc');write_report(self.project,report)
        page=(self.project/'materials_1.html').read_text()
        self.assertNotIn('<script>',page)
        self.assertIn('&lt;script&gt;',page)
        self.assertIn('not a measured bill of quantities',page)
        self.assertNotIn('=CMD()', (self.project/'materials_1.csv').read_text())
        self.assertIn('material-report.css',page)
        self.assertNotIn(str(self.project),page)


if __name__=='__main__':unittest.main()
