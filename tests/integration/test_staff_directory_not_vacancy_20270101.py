from predoc_pipeline.core.output_quality import application_url_issue


def test_staff_directory_page_is_not_a_vacancy():
    assert (
        application_url_issue("https://www.piie.com/experts")
        == "generic-program-information-page"
    )
    assert application_url_issue("https://www.piie.com/about/employment/research-analyst") is None
