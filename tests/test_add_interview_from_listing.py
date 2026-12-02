"""'+ Add interview' on the Interviews page: choose an owned application, then the usual form.

Real requests and services on the synthetic database used by the other interview tests.
"""
import unittest
from unittest.mock import patch

from db import DatabaseError
import test_edit_delete_interview as edit_tests

CHOOSER = '/interviews/new'


class AddInterviewFromListingTests(unittest.TestCase):
    setUp = edit_tests.EditDeleteInterviewTests.setUp
    tearDown = edit_tests.EditDeleteInterviewTests.tearDown

    def test_interviews_page_links_to_the_chooser(self):
        html = self.client.get('/interviews').get_data(as_text=True)

        self.assertIn(f'href="{CHOOSER}"', html)
        self.assertIn('+ Add interview', html)

    def test_chooser_lists_only_the_users_own_applications(self):
        response = self.client.get(CHOOSER)
        html = response.get_data(as_text=True)

        self.assertEqual(response.status_code, 200)
        self.assertIn('<option value="501">', html)
        self.assertNotIn('value="502"', html)
        self.assertNotIn('Other role', html)
        self.assertEqual([kind for kind, _ in self.database.queries], ['applications'])

    def test_chooser_escapes_application_text(self):
        self.database.applications[501].update(company='Synthetic <company>', job_title='Synthetic <role>')

        html = self.client.get(CHOOSER).get_data(as_text=True)

        self.assertIn('Synthetic &lt;role&gt; · Synthetic &lt;company&gt;', html)
        self.assertNotIn('<role>', html)

    def test_choosing_an_application_opens_its_add_interview_form(self):
        response = self.client.get(CHOOSER + '?application_id=501')

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith('/applications/501/interviews/new'))
        self.assertEqual(self.database.queries, [])

    def test_another_users_application_is_still_refused_by_the_form(self):
        response = self.client.get(CHOOSER + '?application_id=502', follow_redirects=True)

        self.assertEqual(response.status_code, 404)

    def test_a_non_numeric_choice_shows_the_chooser_again(self):
        response = self.client.get(CHOOSER + '?application_id=abc')

        self.assertEqual(response.status_code, 200)
        self.assertIn('<option value="501">', response.get_data(as_text=True))

    def test_without_applications_the_chooser_points_to_add_application(self):
        self.database.applications = {key: row for key, row in self.database.applications.items()
                                      if row['user_id'] != 101}

        html = self.client.get(CHOOSER).get_data(as_text=True)

        self.assertIn('href="/applications/new"', html)
        self.assertNotIn('<select', html)

    def test_chooser_failure_is_styled_and_generic(self):
        with patch('services.interview_service.list_owned_applications',
                   side_effect=DatabaseError('private internal details')):
            response = self.client.get(CHOOSER)

        self.assertEqual(response.status_code, 503)
        self.assertIn(b'Service temporarily unavailable', response.data)
        self.assertNotIn(b'private internal details', response.data)

    def test_chooser_requires_login(self):
        response = self.module.app.test_client().get(CHOOSER)

        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.location.endswith('/login?next=%2Finterviews%2Fnew'))

    def test_chooser_keeps_interviews_active_in_the_navigation(self):
        html = self.client.get(CHOOSER).get_data(as_text=True)

        links = [link for link in html.split('<a ') if 'aria-current="page"' in link]
        self.assertEqual(len(links), 1)
        self.assertIn('href="/interviews"', links[0])


if __name__ == '__main__':
    unittest.main()
