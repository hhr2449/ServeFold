"""Public configuration API for source and offline installs."""
from pathlib import Path

from api18 import search, simulate
from online20 import Dispatch, Worker, online
from compare20 import compare
from extensions20 import extend
from ingest20 import ingest
from turns20 import turns
from study20 import study
from device20 import device
from export20 import export_study, export_windows, replay
from counter20 import counterexample
from windows20 import windows
from research22 import research
from cluster22 import run as placement
from device22 import build as calibrate, quote
from intervene22 import evaluate as intervene
from select22 import choose
from recheck22 import recheck
from replay22 import run as replay_grid
from decision22 import audit as decision
from timing22 import calibrate as generator_profile, predict as generator_predict, choose as generator_choose
from holdout22 import evaluate as holdout
from public22 import build as public_build, query as public_query, select as public_select
from first22 import prepare as first_prepare, recommend as first_recommend
from report22 import report
from free22 import build as forecast_profile, recommend as forecast
from lead22 import train as lead_train, forecast as lead
from sarathi22 import replay as restart
from sku22 import Provider, decide as sku
from tensor22 import build as tensor_profile, predict as tensor
from deploy22 import panel as deploy, judge as audit_deployment
from action22 import advise
from rescore22 import rescore
from explore22 import run as explore
from budgets22 import run as budgets
from online22 import Index as QueryIndex
from price22 import Prices, build as price_grid
from specstudy22 import forecast as speculate, judge as audit_speculation
from robust22 import run as robust_grid
from pipepool22 import predict as pipeline_forecast
from choice22 import pool_choice, select as decode_choice
from kvready22 import select as kv_ready

from version20 import VERSION as __version__
__all__ = ['research', 'placement', 'calibrate', 'quote', 'intervene', 'choose', 'recheck', 'replay_grid', 'simulate', 'search', 'demo', 'online', 'Dispatch', 'Worker', 'compare',
           'extend', 'ingest', 'turns', 'study', 'device', 'export_study', 'export_windows', 'replay', 'counterexample', 'windows',
           'generator_profile', 'generator_predict', 'generator_choose','decision', 'holdout', 'report',
           'public_build', 'public_query', 'public_select', 'first_prepare', 'first_recommend',
           'forecast_profile','forecast','lead_train','lead','restart',
           'Provider','sku','tensor_profile','tensor','deploy','audit_deployment','advise','rescore',
           'explore','budgets','QueryIndex','Prices','price_grid','speculate','audit_speculation',
           'decode_choice','robust_grid','pipeline_forecast','pool_choice','kv_ready']


def demo(out):
    """Run eight shared requests on two replicas and save per-request data."""
    return simulate(Path(__file__).resolve().parents[1] / 'examples/api18/cluster.json', out=out)
