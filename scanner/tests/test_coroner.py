"""
Tests for the rule-based coroner.

Verifies that RuleBasedCoroner.explain() generates correct explanations for
all detector types and satisfies property P07 (completeness and structure).
"""

from __future__ import annotations

from hypothesis import given, strategies as st

from zombiescope.coroner.rule_based import RuleBasedCoroner
from zombiescope.detectors.base import Finding


# Detector IDs and minimal Finding examples for each
DETECTOR_FIXTURES = {
    "ebs_unattached": {
        "size_label": "100 GiB",
        "age_days": 42,
        "evidence": ["Volume is in available state", "Created 42 days ago"],
    },
    "elastic_ip": {
        "size_label": "N/A",
        "age_days": 15,
        "evidence": ["Not associated with any instance", "Allocated 15 days ago"],
    },
    "stopped_instance": {
        "size_label": "250 GiB",
        "age_days": 30,
        "evidence": ["Instance is stopped", "Contains 3 volumes", "250 GiB total storage"],
    },
    "orphan_snapshot": {
        "size_label": "50 GiB",
        "age_days": 95,
        "evidence": ["Snapshot is orphaned", "Source volume does not exist", "No AMI references"],
    },
    "load_balancer": {
        "size_label": "N/A",
        "age_days": 60,
        "evidence": ["ALB with no healthy targets", "No registered instances"],
    },
    "nat_gateway": {
        "size_label": "N/A",
        "age_days": 20,
        "evidence": ["Processed < 1 MB in 14 days", "No outbound traffic detected"],
    },
}

ALL_DETECTOR_IDS = list(DETECTOR_FIXTURES.keys())


class TestRuleBasedCoroner:
    """Test suite for RuleBasedCoroner."""

    def test_coroner_explain_returns_dict_with_required_keys(self):
        """Verify that explain() returns a dict with required keys."""
        coroner = RuleBasedCoroner()
        
        for detector_id in ALL_DETECTOR_IDS:
            fixture = DETECTOR_FIXTURES[detector_id]
            finding = Finding(
                detector_id=detector_id,
                resource_type="AWS::EC2::Volume",
                display_id="vol-demo0001",
                region="us-east-1",
                size_label=fixture["size_label"],
                age_days=fixture["age_days"],
                evidence=fixture["evidence"],
                monthly_cost_usd=10.0,
            )
            
            result = coroner.explain(finding)
            
            # Check keys
            assert isinstance(result, dict)
            assert "cause_of_death" in result
            assert "risk" in result
            assert "check_first" in result
            
            # Check types
            assert isinstance(result["cause_of_death"], str)
            assert isinstance(result["risk"], str)
            assert isinstance(result["check_first"], list)
            assert all(isinstance(item, str) for item in result["check_first"])
            
            # Check content is non-empty
            assert len(result["cause_of_death"]) > 0
            assert len(result["risk"]) > 0
            assert len(result["check_first"]) > 0

    def test_coroner_explain_for_ebs_unattached(self):
        """Verify EBS unattached detector coroner output."""
        coroner = RuleBasedCoroner()
        finding = Finding(
            detector_id="ebs_unattached",
            resource_type="AWS::EC2::Volume",
            display_id="vol-demo0001",
            region="us-east-1",
            size_label="100 GiB",
            age_days=42,
            evidence=["Volume is in available state", "Created 42 days ago"],
            monthly_cost_usd=8.0,
        )
        
        result = coroner.explain(finding)
        
        # Verify cause_of_death contains formatted values
        assert "42" in result["cause_of_death"]  # age_days
        assert "100 GiB" in result["cause_of_death"]  # size_label
        assert "unattached" in result["cause_of_death"].lower() or "attached" in result["cause_of_death"].lower()
        
        # Verify risk mentions data loss
        assert "data" in result["risk"].lower()
        
        # Verify check_first has multiple items
        assert len(result["check_first"]) >= 1

    def test_coroner_explain_for_elastic_ip(self):
        """Verify Elastic IP detector coroner output."""
        coroner = RuleBasedCoroner()
        finding = Finding(
            detector_id="elastic_ip",
            resource_type="AWS::EC2::EIP",
            display_id="eip-demo0002",
            region="us-east-1",
            size_label="N/A",
            age_days=15,
            evidence=["Not associated with any instance"],
            monthly_cost_usd=3.65,
        )
        
        result = coroner.explain(finding)
        
        # Verify age is formatted
        assert "15" in result["cause_of_death"]
        
        # Verify risk and checks are present
        assert len(result["risk"]) > 0
        assert len(result["check_first"]) >= 1

    def test_coroner_explain_for_stopped_instance(self):
        """Verify stopped instance detector coroner output."""
        coroner = RuleBasedCoroner()
        finding = Finding(
            detector_id="stopped_instance",
            resource_type="AWS::EC2::Instance",
            display_id="i-demo0003",
            region="us-east-1",
            size_label="250 GiB",
            age_days=30,
            evidence=["Instance is stopped", "Contains 3 volumes"],
            monthly_cost_usd=25.0,
        )
        
        result = coroner.explain(finding)
        
        # Verify formatting
        assert "30" in result["cause_of_death"]
        assert "250 GiB" in result["cause_of_death"]
        
        # Verify mentions stopping/termination
        assert any(kw in result["risk"].lower() for kw in ["terminating", "destroy", "lost"])

    def test_coroner_explain_for_orphan_snapshot(self):
        """Verify orphan snapshot detector coroner output."""
        coroner = RuleBasedCoroner()
        finding = Finding(
            detector_id="orphan_snapshot",
            resource_type="AWS::EC2::Snapshot",
            display_id="snap-demo0004",
            region="us-east-1",
            size_label="50 GiB",
            age_days=95,
            evidence=["Snapshot is orphaned", "Source volume does not exist"],
            monthly_cost_usd=2.50,
        )
        
        result = coroner.explain(finding)
        
        # Verify formatting
        assert "95" in result["cause_of_death"]
        
        # Changed on purpose (thirteenth review, item 6b): AWS Recycle Bin can restore.
        assert "cannot be restored unless a Recycle Bin retention rule matches it" in result["risk"]
        assert "permanent" not in result["risk"].lower()

    def test_coroner_explain_for_load_balancer(self):
        """Verify load balancer detector coroner output."""
        coroner = RuleBasedCoroner()
        finding = Finding(
            detector_id="load_balancer",
            resource_type="AWS::ElasticLoadBalancingV2::LoadBalancer",
            display_id="alb-demo0005",
            region="us-east-1",
            size_label="N/A",
            age_days=60,
            evidence=["ALB with no healthy targets"],
            monthly_cost_usd=16.50,
        )
        
        result = coroner.explain(finding)
        
        # Verify age is formatted
        assert "60" in result["cause_of_death"]
        
        # Verify checks are present
        assert len(result["check_first"]) >= 1

    def test_coroner_explain_for_nat_gateway(self):
        """Verify NAT gateway detector coroner output."""
        coroner = RuleBasedCoroner()
        finding = Finding(
            detector_id="nat_gateway",
            resource_type="AWS::EC2::NatGateway",
            display_id="nat-demo0006",
            region="us-east-1",
            size_label="N/A",
            age_days=20,
            evidence=["Processed < 1 MB in 14 days"],
            monthly_cost_usd=32.85,
        )
        
        result = coroner.explain(finding)
        
        # Verify age is formatted
        assert "20" in result["cause_of_death"]
        
        # Verify risk mentions connectivity
        assert any(kw in result["risk"].lower() for kw in ["traffic", "connectivity", "access"])

    def test_coroner_explain_unknown_detector_raises(self):
        """Verify that unknown detector_id raises ValueError."""
        coroner = RuleBasedCoroner()
        finding = Finding(
            detector_id="unknown_detector",
            resource_type="AWS::Unknown::Resource",
            display_id="unknown-demo0007",
            region="us-east-1",
            size_label="N/A",
            age_days=10,
            evidence=["Unknown"],
            monthly_cost_usd=0.0,
        )
        
        try:
            coroner.explain(finding)
            assert False, "Expected ValueError for unknown detector_id"
        except ValueError as e:
            assert "unknown_detector" in str(e).lower()

    # Property test P07: completeness for all detector IDs
    @given(detector_id=st.sampled_from(ALL_DETECTOR_IDS))
    def test_property_coroner_explains_all_detectors(self, detector_id: str):
        """Property P07: RuleBasedCoroner has an explanation for every detector."""
        coroner = RuleBasedCoroner()
        fixture = DETECTOR_FIXTURES[detector_id]
        
        finding = Finding(
            detector_id=detector_id,
            resource_type="AWS::Test::Resource",
            display_id="test-demo0000",
            region="us-east-1",
            size_label=fixture["size_label"],
            age_days=fixture["age_days"],
            evidence=fixture["evidence"],
            monthly_cost_usd=1.0,
        )
        
        result = coroner.explain(finding)
        
        # Verify structure
        assert isinstance(result, dict)
        assert "cause_of_death" in result
        assert "risk" in result
        assert "check_first" in result
        
        # Verify all values are non-empty strings/lists
        assert isinstance(result["cause_of_death"], str) and len(result["cause_of_death"]) > 0
        assert isinstance(result["risk"], str) and len(result["risk"]) > 0
        assert isinstance(result["check_first"], list) and len(result["check_first"]) > 0
        
        # Verify all check_first items are strings
        for item in result["check_first"]:
            assert isinstance(item, str) and len(item) > 0

    @given(age=st.integers(min_value=0, max_value=365))
    def test_property_coroner_formats_age_in_cause_of_death(self, age: int):
        """Verify that age_days is formatted into cause_of_death."""
        coroner = RuleBasedCoroner()
        
        # Test with EBS unattached (simplest case)
        finding = Finding(
            detector_id="ebs_unattached",
            resource_type="AWS::EC2::Volume",
            display_id="vol-test-001",
            region="us-east-1",
            size_label="100 GiB",
            age_days=age,
            evidence=["Test evidence"],
            monthly_cost_usd=1.0,
        )
        
        result = coroner.explain(finding)
        
        # Verify age appears in cause_of_death
        assert str(age) in result["cause_of_death"]
