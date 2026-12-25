# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: MIT-0
"""Only the long section of a document waits, and every section is saved."""

SECTIONS = {
    "1": "Payslip",
    "2": "Bank-Statement",
    "3": "Homeowners-Insurance-Application",
}


def test_each_section_takes_the_path_of_its_own_length(scenario, external_agent):
    profile = scenario.install_profile(external_agent.settings)
    key = scenario.upload("lending_package", profile)

    external_agent.finish(external_agent.wait_for_request(scenario, key, "2"))
    row = scenario.wait(key)

    asked = {
        section: external_agent.requests(row["WorkflowExecutionArn"], section)
        for section in SECTIONS
    }
    assert {
        section: [
            (r["section"]["class_name"], len(r["section"]["pages"]), r["mode"])
            for r in requests
        ]
        for section, requests in asked.items()
    } == {
        "1": [("Payslip", 1, "sync")],
        "2": [("Bank-Statement", 3, "async")],
        "3": [("Homeowners-Insurance-Application", 2, "sync")],
    }
    states = scenario.states_entered(key)
    assert states.count("ExternalExtractionWaitStep") == 1
    assert states.count("ExtractionStep") == 3
    assert scenario.results(key) == [
        {"PayDate": "7/25/2008", "CurrentNetPay": 291.9},
        {"account_holder_name": "Jane Doe", "account_number": "333 008755555"},
        {"Policy Number": "123456", "Expiration Date": "10/9/2010"},
    ]
