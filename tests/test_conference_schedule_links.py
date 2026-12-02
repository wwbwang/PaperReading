import unittest

from bs4 import BeautifulSoup

from scripts.sync_conference_schedule_links import ACCV, accv_links, acmmm_presentations, bmvc_rows


class ConferenceScheduleLinkTests(unittest.TestCase):
    def test_bmvc_excludes_optional_posters_and_commented_out_oral_slots(self):
        page = BeautifulSoup("""
          <main>
            <div class="tableevent"><details><summary>Oral session</summary><table>
              <!-- <tr><td>705</td><td><div class="oralcell"><div>Optional</div><div>A</div></div></td></tr> -->
              <tr><td>768</td><td><div class="oralcell"><div>Oral Title</div><div>B</div></div></td></tr>
            </table></details></div>
            <div class="tableevent"><details><summary>Poster session</summary><table class="responsive-table">
              <tr><td>705</td><td>Optional (Oral Presentation, Optional Poster)</td><td>A</td></tr>
              <tr><td>3: 26</td><td>Poster Title</td><td>C</td></tr>
            </table></details></div>
          </main>
        """, "html.parser")
        self.assertEqual(list(bmvc_rows(page)), [
            ("Oral", "768", "Oral Title", "B"),
            ("Poster", "26", "Poster Title", "C"),
        ])

    def test_accv_uses_the_actual_poster_anchor_for_an_oral_paper(self):
        class Cache:
            def get(self, url):
                return b"""
                  <article class="session oral" id="oral-4"><ul>
                    <li class="paper" data-presentation-id="O4-1">
                      <div class="paper-title"><a href="https://openreview.net/forum?id=1234567890">Talk</a></div>
                    </li>
                  </ul></article>
                  <article class="session poster" id="poster-2"><ul>
                    <li class="paper" data-presentation-id="O4-1">
                      <div class="paper-title"><a href="https://openreview.net/forum?id=1234567890">Talk</a></div>
                    </li>
                  </ul></article>
                """

        evidence = accv_links(Cache(), [{"id": "stable-id", "paper_url": "https://openreview.net/forum?id=1234567890"}],
                              {"Oral": {"stable-id"}, "Poster": {"stable-id"}})
        self.assertEqual(evidence, {
            "Oral": {"stable-id": ACCV + "#oral-4:~:text=O4%2D1"},
            "Poster": {"stable-id": ACCV + "#poster-2"},
        })

    def test_acmmm_agenda_limits_reports_to_in_person_technical_sessions(self):
        dataset = {"tags": [{"name": "Dataset"}], "programs": [[{"id": 1}]]}
        virtual = {"tags": [{"name": "Virtual"}], "programs": [[{"id": 2}]]}
        workshop = {"tags": [], "programs": [[{"id": 3}]]}
        agenda = {
            "event_basics": {"event_name": "ACM Multimedia 2025", "timezone": "Europe/Dublin"},
            "agenda": [
                {"date": "Oct 29, 2025", "time_ranges": [["10:00", [[{"sessions": [dataset, virtual]}]]]]},
                {"date": "Oct 27, 2025", "time_ranges": [["10:00", [[{"sessions": [workshop]}]]]]},
            ],
        }
        self.assertEqual(list(acmmm_presentations(agenda)), [{"id": 1}])
