import copy
import json
import unittest
from studio.scale import estimate_scale, validate_scale, parse_scale, rectifier
from studio.estimates import auto_settings


def scale_observation():
    # Synthetic plane: door spans 1/16 of width, 1/3 of height.
    return {'facade_visible':True,'facade_quad':[[100,100],[900,100],[900,900],[100,900]],
            'references':[
                {'object':'Front door width','axis':'width','segment':[[400,700],[450,700]],
                 'assumed_size_m':[0.9,1.2],'depth_relation':'same_facade_plane',
                 'reason':'Assumed typical entrance size; attached to facade.'},
                {'object':'Front door height','axis':'height','segment':[[400,1900/3],[400,900]],
                 'assumed_size_m':[2.0,2.2],'depth_relation':'same_facade_plane',
                 'reason':'Assumed entrance height; not a measured dimension.'}],
            'notes':['Synthetic test observations, not model output.']}


class ScaleTests(unittest.TestCase):
    def test_ratio_ranges_with_geometry_margin(self):
        result=estimate_scale(scale_observation())
        self.assertTrue(result['available'])
        self.assertEqual(result['width_m_range'],[11.52,23.04])
        self.assertEqual(result['height_m_range'],[4.8,7.92])
        self.assertEqual(result['confidence'],'low')
        self.assertEqual(result['references'][0]['rectified_fraction'],0.0625)

    def test_projective_rectification_preserves_same_plane_ratios(self):
        # Independent forward projective transform of a unit plane.
        def project(u,v):
            den=1+0.3*u+0.1*v
            return [(0.6*u+0.1*v+0.15)/den*1000,(0.05*u+0.65*v+0.1)/den*1000]
        data=scale_observation()
        data['facade_quad']=[project(u,v) for u,v in [(0,0),(1,0),(1,1),(0,1)]]
        data['references'][0]['segment']=[project(.4,.9),project(.4625,.9)]
        data['references'][1]['segment']=[project(.4,2/3),project(.4,1)]
        result=estimate_scale(data)
        self.assertEqual(result['width_m_range'],[11.52,23.04])
        self.assertEqual(result['height_m_range'],[4.8,7.92])
        undo=rectifier(data['facade_quad'])
        for actual,expected in zip(undo(project(.37,.62)),(.37,.62)):
            self.assertAlmostEqual(actual,expected,places=9)

    def test_unknown_depth_and_missing_axis_do_not_invent_area(self):
        for depth in ('different_depth','uncertain'):
            data=scale_observation();data['references'][0]['depth_relation']=depth
            result=estimate_scale(data)
            self.assertFalse(result['available'])
            self.assertEqual(len(result['rejected_references']),1)
        data=scale_observation();data['references']=[]
        self.assertFalse(estimate_scale(data)['available'])
        data.update(facade_visible=False,facade_quad=[])
        self.assertFalse(estimate_scale(data)['available'])

    def test_conflicting_clues_do_not_produce_confident_average(self):
        data=scale_observation();ref=copy.deepcopy(data['references'][0]);ref['assumed_size_m']=[3,4]
        data['references'].append(ref)
        result=estimate_scale(data)
        self.assertFalse(result['available'])
        self.assertTrue(any('conflict' in note for note in result['notes']))

    def test_partial_dimensions_and_reasons_are_available_without_inventing_area(self):
        data=scale_observation();data['references']=data['references'][:1]
        result=estimate_scale(data)
        self.assertFalse(result['available'])
        self.assertEqual(result['width_m_range'],[11.52,23.04])
        self.assertIsNone(result['height_m_range'])
        self.assertIn('No usable height reference',result['unavailable_reasons'][0])
        data.update(facade_visible=False,facade_quad=[],references=[])
        self.assertIn('front outline',estimate_scale(data)['unavailable_reasons'][0])

    def test_tiny_zero_diagonal_and_distant_segments_rejected(self):
        for points in ([[400,700],[401,700]],[[400,700],[400,700]],[[400,700],[450,850]],[[0,0],[50,0]]):
            data=scale_observation()
            if points==[[0,0],[50,0]]:data['facade_quad']=[[400,400],[900,400],[900,900],[400,900]]
            data['references'][0]['segment']=points
            self.assertFalse(estimate_scale(data)['available'])

    def test_multiple_consistent_clues_keep_broad_bounds(self):
        data=scale_observation();ref=copy.deepcopy(data['references'][0]);ref['assumed_size_m']=[1.0,1.1]
        data['references'].append(ref)
        self.assertEqual(estimate_scale(data)['width_m_range'],[11.52,23.04])

    def test_invalid_json_geometry_and_priors_rejected(self):
        mutations=[lambda d:d.update(extra=True),lambda d:d.update(facade_visible='true'),
                   lambda d:d.update(facade_quad=[[100,100],[900,900],[900,100],[100,900]]),
                   lambda d:d['facade_quad'][0].__setitem__(0,float('nan')),
                   lambda d:d['references'][0].update(assumed_size_m=[1,1]),
                   lambda d:d['references'][0].update(assumed_size_m=[True,2]),
                   lambda d:d['references'][0].update(depth_relation='maybe')]
        for mutate in mutations:
            data=scale_observation();mutate(data)
            with self.assertRaises(ValueError):validate_scale(data)
        self.assertEqual(parse_scale('```json\n'+json.dumps(scale_observation())+'\n```'),scale_observation())
        with self.assertRaises(ValueError):parse_scale('not json')

    def test_only_automatic_settings_are_accepted(self):
        self.assertEqual(auto_settings(),{'mode':'auto','waste_percent':10})
        for data in ({'width':10,'height':8},{'mode':'manual'},{'waste_percent':-1},{'waste_percent':float('nan')}):
            with self.assertRaises(ValueError):auto_settings(data)


if __name__=='__main__':unittest.main()
