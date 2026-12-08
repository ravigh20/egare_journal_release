from pathlib import Path
import sys
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from egare.kubernetes import parse_kubernetes

PACKAGE_ROOT = Path(__file__).resolve().parents[2]
SRC = PACKAGE_ROOT/'sources'
CASE_CONFIGS = [
    ('online-boutique','Online Boutique v0.10.5','gcp',[SRC/'online-boutique-v0.10.5.yaml'],'GoogleCloudPlatform/microservices-demo','v0.10.5'),
    ('bank-of-anthos','Bank of Anthos','gcp',sorted((SRC/'bank').glob('*.yaml')),'GoogleCloudPlatform/bank-of-anthos','main retrieved 2026-08-08'),
    ('aws-retail','AWS Retail Store Sample v0.4.0','aws',[SRC/'aws-retail-v0.4.0.yaml'],'aws-containers/retail-store-sample-app','0.4.0'),
    ('aks-store','Azure AKS Store Demo','azure',[SRC/'aks-store-main-2026-08-08.yaml'],'Azure-Samples/aks-store-demo','main retrieved 2026-08-08'),
]

@pytest.fixture(scope='session')
def graphs():
    result={}
    for cid,name,provider,paths,label,version in CASE_CONFIGS:
        result[cid]=parse_kubernetes(paths,architecture_id=cid,name=name,provider=provider,source_label=label,source_version=version,retrieval_date='2026-08-08')
    return result
